"""Popups et écritures : staking, dividendes, taux prérempli, KPI et bandeaux."""
import unittest

from support import app, dividend, lot, portfolio, position, reward, run_js, sale


def crypto(purchases=(), **keys):
    return portfolio(crypto=[position(purchases, **keys)])


def securities(purchases=(), **keys):
    divs = keys.pop("divs", [])
    trades = keys.pop("trades", [])
    return portfolio(cto=[position(purchases, **keys)], ctoDivs=divs, ctoTrades=trades)


LOTS = "return {lots:DATA.crypto[0].purchases,errors:LOG.errors,forms:LOG.forms,toasts:LOG.toasts};"
DIVS = "return {divs:DATA.ctoDivs,errors:LOG.errors,toasts:LOG.toasts,confirms:LOG.confirms,view:spotView.cto};"


class Staking(unittest.TestCase):
    def test_create(self):
        r = run_js(crypto(), "await stakingDialog(1);" + LOTS, forms=[{"date": "2025-06-30", "qty": "0.03"}])
        self.assertEqual(r["forms"][0]["fields"], ["date", "qty"])
        new = r["lots"][0]
        self.assertEqual((new["kind"], new["qty"], new["price"], new["fees"]), ("staking", 0.03, 0, 0))

    def test_refused(self):
        for typed in ({"date": "", "qty": "1"}, {"date": "2999-01-01", "qty": "1"}, {"date": "2025-01-01", "qty": "0"},
                      {"date": "2025-01-01", "qty": "abc"}):
            with self.subTest(typed=typed):
                r = run_js(crypto(), "await stakingDialog(1);" + LOTS, forms=[typed])
                self.assertEqual((r["lots"], len(r["errors"])), ([], 1))

    def test_archived(self):
        r = run_js(crypto(archived=True), "await stakingDialog(1);" + LOTS)
        self.assertEqual((r["lots"], r["forms"], len(r["toasts"])), ([], [], 1))

    def test_edit(self):
        r = run_js(crypto([lot("2025-01-01", 1, 10), reward("2025-02-01", 0.03)]),
                   "await stakingDialog(1,1);" + LOTS, forms=[{"date": "2025-02-02", "qty": "0.04"}])
        self.assertEqual(r["forms"], [{"title": "Edit staking reward", "fields": ["date", "qty"],
                                       "values": {"date": "2025-02-01", "qty": "0.03"}}])
        edited = r["lots"][1]
        self.assertEqual((edited["kind"], edited["date"], edited["qty"], edited["price"], edited["fees"]),
                         ("staking", "2025-02-02", 0.04, 0, 0))
        self.assertEqual(r["lots"][0], lot("2025-01-01", 1, 10))

    def test_edit_refused(self):
        lots = [reward("2025-02-01", 0.03)]
        r = run_js(crypto(lots), "await stakingDialog(1,0);" + LOTS, forms=[{"qty": "0"}])
        self.assertEqual((r["lots"], len(r["errors"])), (lots, 1))

    def test_each_kind_has_its_own_dialog(self):
        data = crypto([lot("2025-01-01", 1, 10), reward("2025-02-01", 1)])
        html = run_js(data, "expanded.crypto1=true;return renderSpot('crypto');")
        self.assertIn("lotDialog('crypto',1,0)", html)
        self.assertIn("stakingDialog(1,1)", html)
        self.assertNotIn("lotDialog('crypto',1,1)", html)
        r = run_js(data, "await lotDialog('crypto',1,0);" + LOTS, forms=[{"qty": "2"}])
        self.assertEqual(r["forms"][0]["fields"], ["date", "qty", "price", "fees", "fxManual"])
        self.assertNotIn("kind", r["lots"][0])

    def test_free_buy_needs_no_rate_field(self):
        r = run_js(crypto([lot("2025-01-01", 1, 0)]), "await lotDialog('crypto',1,0);" + LOTS)
        self.assertEqual(r["forms"][0]["fields"], ["date", "qty", "price", "fees"])

    def test_securities_lot_has_no_kind(self):
        r = run_js(securities([lot("2025-01-01", 1, 10)]),
                   "await lotDialog('cto',1,0);return {l:DATA.cto[0].purchases[0]};",
                   forms=[{"qty": "2"}])
        self.assertNotIn("kind", r["l"])
        self.assertEqual(r["l"]["qty"], 2)

    def test_render(self):
        data = crypto([reward("2025-01-01", 0.03)])
        html = run_js(data, "expanded.crypto1=true;return renderSpot('crypto');")
        self.assertIn("Staking received: 0.03 (≈ 75.00 € at today's price)", html)
        self.assertIn("+ Staking", html)
        self.assertNotIn("+ Dividend", html)
        html = run_js(crypto([lot("2025-01-01", 1, 5)]), "expanded.crypto1=true;return renderSpot('crypto');")
        self.assertNotIn("Staking received", html)


class Dividends(unittest.TestCase):
    NEW = {"date": "2025-05-01", "amount": "100"}

    def test_create_same_currency(self):
        r = run_js(securities(), "await divDialog(1);" + DIVS, forms=[self.NEW])
        self.assertEqual(r["divs"], [dividend(1, "2025-05-01", 100, "eur", 1, "auto")])
        self.assertEqual(r["view"], "dividends")

    def test_create_without_list(self):
        data = securities(currency="usd")
        del data["ctoDivs"]
        r = run_js(data, "await divDialog(1);" + DIVS, forms=[self.NEW])
        self.assertEqual(r["divs"], [dividend(1, "2025-05-01", 100)])

    def test_refused(self):
        for typed in ({"date": ""}, {"date": "2999-01-01"}, {"amount": "0"}, {"amount": "x"}, {"currency": ""}):
            with self.subTest(typed=typed):
                r = run_js(securities(), "await divDialog(1);" + DIVS, forms=[{**self.NEW, **typed}])
                self.assertEqual((r["divs"], len(r["errors"])), ([], 1))

    def test_kpis(self):
        divs = [dividend(1, "2025-05-01", 100, rate=0.9, source="ok"), dividend(2, "2025-05-02", 50),
                dividend(3, "2025-05-03", 50, rate=0.9, source="ko"),
                dividend(4, "2025-05-04", 7, "eur", 1, "auto", pos_id=99)]
        r = run_js(securities(divs=divs), "return calcDivKpis();")
        self.assertEqual(r, {"total": 97, "countFx": 2, "countNoFx": 2})
        self.assertIn("Deleted position", run_js(securities(divs=divs), "return renderDivs();"))

    def edit(self, typed, **keys):
        d = dividend(1, "2025-05-01", 100, rate=0.9, source="ok")
        d.update(keys)
        r = run_js(securities(divs=[d]), "await divDialog(1,1);" + DIVS, forms=[typed])
        self.assertEqual(r["errors"], [])
        return r["divs"][0]

    def test_edit_rate(self):
        self.assertEqual(self.edit({"date": "2025-05-02"})["fxRateSource"], "ko")
        d = self.edit({"currency": "eur"})
        self.assertEqual((d["fxRate"], d["fxRateSource"]), (1, "auto"))
        d = self.edit({"date": "2025-05-02", "fxManual": "0.95"})
        self.assertEqual((d["fxRate"], d["fxRateSource"]), (0.95, "manual"))
        d = self.edit({"amount": "120"})
        self.assertEqual((d["amount"], d["fxRate"], d["fxRateSource"]), (120, 0.9, "ok"))

    def test_archived_position_is_frozen(self):
        data = securities(archived=True, divs=[dividend(1, "2025-05-01", 100)])
        r = run_js(data, "await divDialog(1);await divDialog(1,1);await delDiv(1);" + DIVS)
        self.assertEqual((len(r["divs"]), len(r["toasts"]), r["confirms"]), (1, 3, []))

    def test_delete_orphan(self):
        r = run_js(securities(divs=[dividend(1, "2025-05-01", 100, pos_id=99)]), "await delDiv(1);" + DIVS)
        self.assertEqual((r["divs"], len(r["confirms"])), ([], 1))

    def test_position_with_dividends_cannot_be_deleted(self):
        divs = [dividend(1, "2025-05-01", 1), dividend(2, "2025-05-02", 1)]
        code = "await delPos('cto',1);return {n:DATA.cto.length,t:LOG.toasts,c:LOG.confirms};"
        r = run_js(securities(divs=divs, trades=[sale(1, "2025-01-01", 1)]), code)
        self.assertEqual((r["n"], r["c"], len(r["t"])), (1, [], 1))
        self.assertIn("1 sale and 2 dividends", r["t"][0])
        self.assertEqual(run_js(securities(), code)["n"], 0)

    def test_pnl_is_untouched(self):
        lots = [lot("2025-01-01", 1, 2000)]
        code = "return [calcPos(DATA.cto[0],DATA.ctoTrades),renderSpot('cto').match(/kpi-value[^<]*<|>[^<]*€</g)];"
        self.assertEqual(run_js(securities(lots), code),
                         run_js(securities(lots, divs=[dividend(1, "2025-05-01", 9, "eur", 1, "auto")]), code))


class PrefilledRate(unittest.TestCase):
    def test_lot(self):
        code = "await lotDialog('cto',1,0);return DATA.cto[0].purchases[0];"
        data = securities([lot("2025-01-01", 1, 100, rate=0.9)], currency="usd")
        r = run_js(data, code, forms=[{"date": "2025-01-02"}])
        self.assertEqual(r["fxRateSource"], "ko")
        r = run_js(data, code, forms=[{"price": "101"}])
        self.assertEqual((r["fxRate"], r["fxRateSource"]), (0.9, "ok"))
        r = run_js(data, code, forms=[{"date": "2025-01-02", "fxManual": "0.95"}])
        self.assertEqual((r["fxRate"], r["fxRateSource"]), (0.95, "manual"))
        # devise de la position égale à celle d'Options : le taux 1 l'emporte sur l'ancien
        r = run_js(securities([lot("2025-01-01", 1, 100, rate=0.9)]), code, forms=[{"date": "2025-01-02"}])
        self.assertEqual((r["fxRate"], r["fxRateSource"]), (1, "auto"))

    def test_sale(self):
        code = "await saleDialog('cto',1,1);return DATA.ctoTrades[0];"
        for currency, expected in (("usd", (0.9, "ko")), ("eur", (1, "auto"))):
            data = securities([lot("2025-01-01", 1, 100)],
                              trades=[sale(1, "2025-02-01", 1, currency=currency, fxRateSell=0.9, fxRateSellSource="ok")])
            r = run_js(data, code, forms=[{"sellDate": "2025-02-02"}])
            self.assertEqual((r["fxRateSell"], r["fxRateSellSource"]), expected)

    def test_history(self):
        code = "await histoDialog(0);return DATA.historique[0];"
        data = portfolio(historique=[{"year": 2023, "currency": "usd", "securities": 1, "crypto": 0, "total": 1,
                                      "fxRate": 0.9, "fxRateSource": "frankfurter", "classes": {}}])
        r = run_js(data, code, forms=[{"year": "2022"}])
        self.assertEqual(r["fxRateSource"], "ko")
        r = run_js(data, code, forms=[{"currency": "eur"}])
        self.assertEqual((r["fxRate"], r["fxRateSource"]), (1, "auto"))
        r = run_js(data, code, forms=[{"year": "2022", "fxManual": "0,95"}])
        self.assertEqual((r["fxRate"], r["fxRateSource"]), (0.95, "manual"))


class ScreensAndOptions(unittest.TestCase):
    KPI = ("const k=h=>[...h.matchAll(/kpi-value[^>]*>([^<]*)</g)].slice(0,4).map(m=>m[1]);"
           "return {spot:k(renderSpot('crypto')),dash:k(renderDash()),fx:shouldShowFxBanner(),"
           "arch:hasArchivedFxCulprit(),orphan:shouldShowOrphanBanner(),temporal:shouldShowTemporalBanner()};")

    def test_staking_only_portfolio(self):
        r = run_js(crypto([reward("2025-01-01", 1)]), self.KPI)
        self.assertEqual(r["spot"], ["0.00 €", "2,500.00 €", "2,500.00 €", "—"])
        self.assertEqual(r["dash"], r["spot"])
        self.assertFalse(r["fx"])

    def test_empty_portfolio(self):
        r = run_js(portfolio(), self.KPI)
        self.assertEqual((r["spot"], r["dash"]), (["—"] * 4, ["—"] * 4))

    def test_no_valuation_without_rate_of_the_day(self):
        data = crypto([lot("2025-01-01", 1, 2000)], currency="usd")
        data["fxRates"] = {}
        r = run_js(data, self.KPI)
        self.assertEqual(r["spot"], ["2,000.00 €", "—", "—", "—"])
        self.assertEqual(r["dash"], r["spot"])

    def test_sold_position_without_rate_does_not_hide_the_valuation(self):
        data = crypto([lot("2025-01-01", 1, 2000)])
        data["crypto"].append(position([lot("2025-01-01", 1, 10)], id=2, currency="usd"))
        data["cryptoTrades"] = [sale(1, "2025-02-01", 1, posId=2)]
        data["fxRates"] = {}
        self.assertEqual(run_js(data, self.KPI)["spot"], ["2,000.00 €", "2,500.00 €", "500.00 €", "25.0%"])

    def test_breach_does_not_light_the_fx_banner(self):
        data = crypto([lot("2025-01-01", 1, 100)])
        data["cryptoTrades"] = [sale(1, "2025-02-01", 2)]
        r = run_js(data, self.KPI)
        self.assertEqual((r["fx"], r["orphan"], r["temporal"]), (False, True, True))

    def test_fx_banner(self):
        self.assertFalse(run_js(crypto([]), self.KPI)["fx"])
        self.assertTrue(run_js(crypto([lot("2025-01-01", 1, 100, source="ko")]), self.KPI)["fx"])
        r = run_js(securities(divs=[dividend(1, "2025-05-01", 1)]), self.KPI)
        self.assertEqual((r["fx"], r["arch"]), (True, False))
        r = run_js(securities(archived=True, divs=[dividend(1, "2025-05-01", 1)]), self.KPI)
        self.assertEqual((r["fx"], r["arch"]), (True, True))

    def test_currency_change_invalidates_dividends(self):
        divs = [dividend(i, "2025-05-01", 1, rate=0.9, source=s) for i, s in enumerate(("ok", "auto", "manual"), 1)]
        r = run_js(securities(archived=True, divs=divs),
                   "renderOptions();optSetCurrency('usd');saveOptions();return DATA.ctoDivs;")
        self.assertEqual([(d["fxRate"], d["fxRateSource"]) for d in r], [(0.9, "ko")] * 3)

    def test_sync_all(self):
        def calls(data):
            api = {"/api/sync": {"stocks_ok": [], "stocks_fail": [], "crypto_ok": [], "crypto_fail": [], "data": data},
                   "/api/syncfx/historique": {"fx_ok": 0, "fx_fail": 0, "data": data}}
            for scope in ("cto-purchases", "crypto-purchases", "cto-divs"):
                api["/api/syncfx/" + scope] = {"fx_ok": [], "fx_fail": [], "data": data}
            return run_js(data, "LOG.calls.length=0;await syncAll();return LOG.calls;", api=api)

        self.assertNotIn("GET /api/syncfx/crypto-purchases", calls(crypto([reward("2025-01-01", 1)])))
        self.assertIn("GET /api/syncfx/crypto-purchases", calls(crypto([lot("2025-01-01", 1, 1)])))
        self.assertEqual(calls(securities(divs=[dividend(1, "2025-05-01", 1)]))[-1], "GET /api/syncfx/cto-divs")
        self.assertNotIn("GET /api/syncfx/cto-divs", calls(securities()))

    def test_format_control(self):
        for divs, valid in (([], True), (None, True), ({}, False), ([1], False)):
            data = portfolio(ctoDivs=divs)
            if divs is None:
                del data["ctoDivs"]
            with self.subTest(divs=divs):
                js = run_js(portfolio(), "return portfolioFormatError(REQ.file);", file=data)
                self.assertEqual(js, app.portfolio_format_error(data))
                self.assertEqual(js is None, valid)
        self.assertIn("2 dividends", run_js(portfolio(ctoDivs=[{}, {}]), "return portfolioSummary(DATA);"))


class Server(unittest.TestCase):
    """Handlers appelés sans serveur ni réseau."""

    def call(self, method, data, *args):
        rates = []

        def fake_rate(base, target, date):
            rates.append((base, target, date))
            if date == "1990-01-01":
                return {"ok": False, "error": "too old"}
            return {"ok": True, "rate": 0.9, "source": "ok"}

        class Fake(app.Handler):
            def __init__(self):
                pass

            def send_json(self, body, status=200):
                self.body = body

        real, app.fetch_fx_rate_at = app.fetch_fx_rate_at, fake_rate
        try:
            app.save_data(data)
            handler = Fake()
            getattr(handler, method)(*args)
        finally:
            app.fetch_fx_rate_at = real
            app.DATA_FILE.unlink(missing_ok=True)
        return handler.body, rates

    def test_sync_dividends(self):
        divs = [dividend(1, "2025-05-01", 1, rate=1, source="manual"), dividend(2, "1990-01-01", 1, rate=0.5, source="ok"),
                dividend(3, "", 1), dividend(4, "2025-05-02", 1, currency=None)]
        body, rates = self.call("handle_syncfx_divs", securities(archived=True, divs=divs))
        self.assertEqual(rates, [("usd", "eur", "2025-05-01"), ("usd", "eur", "1990-01-01")])
        self.assertEqual((len(body["fx_ok"]), len(body["fx_fail"])), (1, 2))
        out = body["data"]["ctoDivs"]
        self.assertEqual([(d["fxRate"], d["fxRateSource"]) for d in out],
                         [(0.9, "ok"), (0.5, "ok"), (None, None), (None, None)])

    def test_sync_lots_skips_free_lots(self):
        data = crypto([reward("2025-01-01", 1), lot("2025-01-02", 1, 5, source="ko")], currency="usd")
        body, rates = self.call("handle_syncfx_lots", data, "crypto")
        self.assertEqual(rates, [("usd", "eur", "2025-01-02")])
        self.assertEqual((len(body["fx_ok"]), body["fx_fail"]), (1, []))


if __name__ == "__main__":
    unittest.main()
