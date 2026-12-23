"""Calculs : coût moyen, brèche, lots gratuits, égalité écran / export."""
import csv
import io
import random
import unittest

from support import FX, app, dividend, lot, portfolio, position, reward, run_js, sale

JS_CALC = """
  const out=[];
  for(const c of REQ.cases){
    DATA.settings.currency=c.cur;
    const r=calcPos(c.pos,c.trades);
    out.push({tq:r.tq,remaining:r.remaining,wac:r.wac,wac_base:r.wacBase,invested_remaining:r.investedRemaining,
      valo:r.valo,gp:r.gp,evol:r.evol,sales:c.trades.map(t=>wacBaseAt(c.pos,t.sellDate,c.trades))});
  }
  return out;
"""


def js_calc(cases):
    return run_js(portfolio(), JS_CALC, cases=cases)


def py_calc(case):
    r = app.calc_pos(case["pos"], case["trades"], case["cur"], FX)
    return {**{k: r[k] for k in ("tq", "remaining", "wac", "wac_base", "invested_remaining", "valo", "gp", "evol")},
            "sales": [r["wac_base_at"](t.get("sellDate")) for t in case["trades"]]}


def case(purchases, trades=(), cur="eur", **keys):
    return {"pos": position(purchases, **keys), "trades": list(trades), "cur": cur}


def random_case(rng):
    def day():
        return None if rng.random() < 0.03 else f"2025-{rng.randint(1, 6):02d}-{rng.randint(1, 5):02d}"

    lots, trades = [], []
    for _ in range(rng.randint(0, 5)):
        qty = rng.choice([0.1, 0.2, 0.3, 1, 2, round(rng.random(), 8)])
        free = rng.random() < 0.25
        source = rng.choice(["ok", "ok", "ok", "auto", "manual", "manual", "ko", None])
        lots.append(lot(day(), qty, 0 if free else round(rng.uniform(1, 5000), 2),
                        0 if free else rng.choice([0, 1.5]),
                        None if source is None else round(rng.uniform(0.5, 1.5), 4), source))
    for i in range(rng.randint(0, 4)):
        trades.append(sale(i + 1, day(), rng.choice([0.1, 0.2, 0.3, 0.5, 1])))
    return case(lots, trades, cur=rng.choice(["eur", "usd"]), livePrice=rng.choice([None, 10, 2500]))


def old_formula(c):
    """Formule de la v2.1.1 : coût moyen de tous les lots, quelle que soit leur date."""
    lots = c["pos"]["purchases"]

    def average(rows):
        qty = sum(l["qty"] for l in rows)
        return sum((l["qty"] * l["price"] + l["fees"]) * l["fxRate"] for l in rows) / qty

    sold = sum(t["qSold"] for t in c["trades"])
    remaining = max(sum(l["qty"] for l in lots) - sold, 0)
    return remaining * average(lots), [average([l for l in lots if l["date"] <= t["sellDate"]])
                                       for t in c["trades"]]


class CalcCase(unittest.TestCase):
    def assertNear(self, a, b, msg=None):
        if a is None or b is None:
            self.assertIs(a, b, msg)
        else:
            self.assertAlmostEqual(a, b, delta=1e-6 * max(1, abs(a), abs(b)), msg=msg)

    def both(self, c):
        """Résultat de l'écran, après avoir vérifié que l'export donne le même."""
        js, py = js_calc([c])[0], py_calc(c)
        self.assertSame(js, py)
        return js

    def assertSame(self, js, py, msg=None):
        for key in py:
            if key == "sales":
                for a, b in zip(js[key], py[key], strict=True):
                    self.assertNear(a, b, msg)
            else:
                self.assertNear(js[key], py[key], f"{key} {msg or ''}")


class AverageCost(CalcCase):
    def test_reward_after_sale(self):
        for sold, invested, pnl in ((0, 2000, 575), (0.5, 1000, 325), (0.9, 200, 125), (1, 0, 75)):
            with self.subTest(sold=sold):
                trades = [sale(1, "2025-02-01", sold)] if sold else []
                r = self.both(case([lot("2025-01-01", 1, 2000), reward("2025-03-01", 0.03)], trades))
                self.assertNear(r["invested_remaining"], invested)
                self.assertNear(r["gp"], pnl)
                self.assertEqual(r["sales"], [2000] if sold else [])

    def test_reward_before_sale(self):
        r = self.both(case([lot("2025-01-01", 1, 2000), reward("2025-01-15", 0.03)], [sale(1, "2025-02-01", 0.5)]))
        self.assertNear(r["sales"][0] * 0.5, 970.873786)
        self.assertNear(r["invested_remaining"], 2000 - 970.873786)

    def test_rebuy_after_full_sale(self):
        r = self.both(case([lot("2025-01-01", 1, 2000), lot("2025-03-01", 1, 4000)], [sale(1, "2025-02-01", 1)]))
        self.assertNear(r["invested_remaining"], 4000)
        self.assertNear(r["wac"], 4000)

    def test_fully_sold_keeps_last_average(self):
        r = self.both(case([lot("2025-01-01", 1, 2000)], [sale(1, "2025-02-01", 1)]))
        self.assertEqual((r["invested_remaining"], r["wac"], r["wac_base"]), (0, 2000, 2000))

    def test_native_average_ignores_fx(self):
        r = self.both(case([lot("2025-01-01", 1, 100, rate=0.9), lot("2025-03-01", 1, 200, rate=None, source="ko")]))
        self.assertEqual((r["wac"], r["wac_base"], r["invested_remaining"]), (150, None, None))

    def test_later_unresolved_lot_does_not_hide_earlier_sale(self):
        r = self.both(case([lot("2025-01-01", 1, 100), lot("2025-03-01", 1, 200, source="ko")],
                           [sale(1, "2025-02-01", 0.5), sale(2, "2025-04-01", 0.5)]))
        self.assertEqual(r["sales"], [100, None])

    def test_float_residue_does_not_leak_into_rebuy(self):
        r = self.both(case([lot("2025-01-01", 0.1, 9), lot("2025-01-01", 0.2, 9), lot("2025-03-01", 1, 50)],
                           [sale(1, "2025-02-01", 0.3)]))
        self.assertEqual((r["wac"], r["invested_remaining"]), (50, 50))

    def test_no_lot(self):
        r = self.both(case([]))
        self.assertEqual((r["wac"], r["wac_base"], r["invested_remaining"], r["remaining"]), (None, None, None, 0))


class FreeLots(CalcCase):
    def test_no_rate_needed(self):
        r = self.both(case([lot("2025-01-01", 1, 2000, rate=0.9), reward("2025-02-01", 0.03)],
                           currency="usd"))
        self.assertNear(r["invested_remaining"], 1800)

    def test_staking_only(self):
        r = self.both(case([reward("2025-01-01", 1)], [sale(1, "2025-02-01", 0.5)]))
        self.assertEqual((r["invested_remaining"], r["wac"], r["sales"], r["gp"]), (0, 0, [0], 1250))
        self.assertIsNone(r["evol"])

    def test_fees_make_the_rate_required(self):
        r = self.both(case([lot("2025-01-01", 1, 0, fees=2, rate=None, source=None)]))
        self.assertIsNone(r["invested_remaining"])


class Breach(CalcCase):
    def test_breach_hides_this_sale_and_next_ones(self):
        r = self.both(case([lot("2025-01-01", 2, 2000), lot("2025-04-01", 9, 1)],
                           [sale(1, "2025-02-01", 1), sale(2, "2025-03-01", 2), sale(3, "2025-05-01", 1)]))
        self.assertEqual(r["sales"], [2000, None, None])
        self.assertEqual((r["invested_remaining"], r["wac"], r["valo"]), (None, None, None))

    def test_same_day_sales_over_stock(self):
        r = self.both(case([lot("2025-01-01", 1, 2000)], [sale(1, "2025-02-01", 0.6), sale(2, "2025-02-01", 0.6)]))
        self.assertEqual(r["sales"], [None, None])

    def test_undated_movements_come_last(self):
        r = self.both(case([lot(None, 1, 100), lot("2025-01-01", 1, 300)],
                           [sale(1, "2025-02-01", 1), sale(2, None, 1)]))
        self.assertEqual(r["sales"], [300, None])
        self.assertEqual(r["invested_remaining"], 0)


class RandomPortfolios(CalcCase):
    @classmethod
    def setUpClass(cls):
        rng = random.Random(22)
        cls.cases = [random_case(rng) for _ in range(5000)]
        cls.js = js_calc(cls.cases)

    def dated(self):
        for c, r in zip(self.cases, self.js):
            moves = c["pos"]["purchases"] + c["trades"]
            if r["invested_remaining"] is not None and all(m.get("date") or m.get("sellDate") for m in moves):
                yield c, r

    def test_screen_equals_export(self):
        for i, (c, r) in enumerate(zip(self.cases, self.js)):
            self.assertSame(r, py_calc(c), f"case {i}")

    def test_cost_is_conserved(self):
        n = 0
        for c, r in self.dated():
            paid = sum((l["qty"] * l["price"] + l["fees"]) * (l["fxRate"] or 0) for l in c["pos"]["purchases"])
            sold = sum(t["qSold"] * w for t, w in zip(c["trades"], r["sales"]))
            self.assertNear(sold + r["invested_remaining"], paid)
            n += 1
        self.assertGreater(n, 500)

    def test_unchanged_without_entry_after_a_sale(self):
        n = 0
        for c, r in self.dated():
            lots = c["pos"]["purchases"]
            if any(l["fxRate"] is None for l in lots):
                continue
            first = min((t["sellDate"] for t in c["trades"]), default="9999")
            if any(l["date"] > first for l in lots):
                continue
            invested, sales = old_formula(c)
            self.assertNear(r["invested_remaining"], invested)
            for a, b in zip(r["sales"], sales, strict=True):
                self.assertNear(a, b)
            n += 1
        self.assertGreater(n, 300)


class Export(unittest.TestCase):
    def files(self, data):
        return {name: list(csv.DictReader(io.StringIO(body.decode("utf-8"))))
                for name, body in app.export_files(data).items()}

    def test_seven_files(self):
        self.assertEqual(list(app.export_files(portfolio())),
                         ["securities_live.csv", "cryptos_live.csv", "securities_sales.csv", "cryptos_sales.csv",
                          "history.csv", "summary.csv", "securities_dividends.csv"])

    def test_staking_columns(self):
        lots = [reward("2025-01-01", 0.01), reward("2025-02-01", 0.02), lot("2025-03-01", 1, 2000)]
        out = self.files(portfolio(crypto=[position(lots)], cto=[position(lots[2:])]))
        rows = out["cryptos_live.csv"]
        self.assertEqual(list(rows[0])[-2:], ["purchase_type", "qty_staking"])
        self.assertEqual([r["purchase_type"] for r in rows if r["row_type"] == "purchase"],
                         ["staking", "staking", "buy"])
        self.assertAlmostEqual(float(rows[0]["qty_staking"]), 0.03)
        self.assertNotIn("purchase_type", out["securities_live.csv"][0])

    def test_breach_empties_cells(self):
        out = self.files(portfolio(cto=[position([lot("2025-01-01", 1, 100), lot("2025-03-01", 5, 100)])],
                                   ctoTrades=[sale(1, "2025-02-01", 2)]))
        row = out["securities_live.csv"][0]
        self.assertEqual([row[k] for k in ("wac", "wac_base", "invested_remaining", "valuation", "pnl")], [""] * 5)
        self.assertEqual(out["securities_sales.csv"][0]["avg_cost_at_sale"], "")

    def test_summary_without_rate_of_the_day(self):
        data = portfolio(cto=[position([lot("2025-01-01", 1, 100)], currency="usd")],
                         crypto=[position([lot("2025-01-01", 1, 2000)])])
        data["fxRates"] = {}
        out = {r["metric"]: r["value"] for r in self.files(data)["summary.csv"]}
        self.assertEqual([out[k] for k in ("total_valuation", "securities_invested", "securities_valuation",
                                           "securities_pnl", "cryptos_valuation", "cryptos_pnl")],
                         ["", "100.0", "", "", "2500.0", "500.0"])

    def test_dividends(self):
        divs = [dividend(1, "2025-05-01", 100, rate=0.9, source="ok"), dividend(2, "2025-06-01", 50),
                dividend(3, "2025-06-02", 7, "eur", 1, "auto", pos_id=99)]
        out = self.files(portfolio(cto=[position(isin="FR1")], ctoDivs=divs))
        rows = out["securities_dividends.csv"]
        self.assertEqual(list(rows[0]), ["id", "pos_id", "name", "ticker", "isin", "currency", "payment_date",
                                         "amount", "fx_rate", "fx_rate_source", "amount_EUR"])
        self.assertEqual([r["amount_EUR"] for r in rows], ["90.0", "", "7"])
        self.assertEqual([r["isin"] for r in rows], ["FR1", "FR1", ""])
        self.assertEqual(len(out["summary.csv"]), 10)
        self.assertEqual(out["summary.csv"][-1], {"metric": "securities_dividends", "value": "97.0", "currency": "EUR"})

    def test_file_without_dividends(self):
        data = portfolio()
        del data["ctoDivs"]
        self.assertIsNone(app.portfolio_format_error(data))
        self.assertEqual(self.files(data)["securities_dividends.csv"], [])


if __name__ == "__main__":
    unittest.main()
