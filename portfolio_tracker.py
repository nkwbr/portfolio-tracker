#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════════╗
║  PORTEFEUILLE — Tracker d'investissement 100% local         ║
║  Usage : python3 portfolio_tracker.py                        ║
║  Ouvre : http://localhost:8080                                ║
║  Données : portfolio_data.json (même dossier)                ║
╚══════════════════════════════════════════════════════════════╝
"""
import http.server, http.cookiejar, json, os, urllib.request, urllib.parse
import webbrowser, threading, ssl, csv, zipfile, io, copy, shutil
from pathlib import Path
from datetime import datetime

# parse_crypto_ticker — source de vérité partagée avec static/app.js (parseCryptoTicker)
# Toute modification des devises acceptées ou de la logique de parsing
# doit être répercutée manuellement dans les deux fichiers.

PORT = 8080
DATA_FILE = Path(__file__).parent / "portfolio_data.json"
STATIC_DIR = Path(__file__).parent / "static"

# Miroir Python de QTY_DECIMALS / QTY_EPS (static/app.js) : tolérance unique de toute
# comparaison portant sur une QUANTITÉ, jamais sur un montant. À modifier dans les deux fichiers.
QTY_DECIMALS = 6
QTY_EPS = 0.5 * 10 ** -QTY_DECIMALS

DEFAULT_DATA = {
    "settings": {
        "currency": "usd",
        "brokers": [],
        "classes": []
    },
    "cto": [],
    "crypto": [],
    "ctoTrades": [],
    "cryptoTrades": [],
    "historique": [],
    "ctoDivs": []
}

class DataFileError(Exception):
    """portfolio_data.json existe mais n'est pas exploitable."""

# Miroir JS : portfolioFormatError (static/app.js) — à modifier dans les deux fichiers.
def portfolio_format_error(data):
    """Contrôle de structure minimal : None si `data` est un portefeuille, sinon le motif (EN).
    Seules les clés sans lesquelles l'interface ne peut rien afficher sont obligatoires ;
    les autres restent facultatives (fichiers antérieurs)."""
    if not isinstance(data, dict):
        return "not a portfolio file"
    for key in ("cto", "crypto", "historique"):
        if key not in data:
            return f'not a portfolio file ("{key}" is missing)'
    for key in ("cto", "crypto", "historique", "ctoTrades", "cryptoTrades", "ctoDivs"):
        rows = data.get(key, [])
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            return f'"{key}" is not a list of entries'
    for key in ("cto", "crypto"):
        for pos in data[key]:
            lots = pos.get("purchases", [])
            if not isinstance(lots, list) or not all(isinstance(l, dict) for l in lots):
                return f'"{key}" contains an invalid purchase list'
    if not isinstance(data.get("settings", {}), dict):
        return '"settings" is invalid'
    return None

def _reject_constant(name):
    # NaN / Infinity : acceptés par Python, refusés par JSON.parse côté navigateur.
    raise ValueError(f"invalid number {name}")

# Fichier ABSENT = premier lancement → portefeuille vide. Fichier PRÉSENT mais inexploitable
# → DataFileError, jamais DEFAULT_DATA : un portefeuille vide affiché à sa place serait
# enregistré par-dessus l'original à la première modification.
def load_data():
    try:
        raw = DATA_FILE.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return copy.deepcopy(DEFAULT_DATA)
    except (OSError, ValueError) as e:
        raise DataFileError(str(e)) from e
    try:
        data = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as e:
        raise DataFileError(str(e)) from e
    reason = portfolio_format_error(data)
    if reason:
        raise DataFileError(reason)
    return data

# Écriture atomique : le JSON est d'abord écrit intégralement dans un fichier
# temporaire du même dossier (même système de fichiers), synchronisé sur disque,
# puis basculé sur DATA_FILE par os.replace — opération atomique. Un arrêt en
# cours d'écriture laisse donc l'ancien JSON intact, jamais un fichier tronqué.
# Le nom du .tmp est FIXE : ce n'est sûr que parce que HTTPServer est mono-thread
# et ne traite qu'une requête à la fois. Passer à ThreadingHTTPServer imposerait
# un nom temporaire unique par écriture.
# Refuse d'écrire (DataFileError) tant que le fichier en place est inexploitable ; seul
# import_data, qui en a fait une copie, passe outre.
def save_data(data, replace_unreadable=False):
    if not replace_unreadable:
        load_data()
    payload = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False)
    tmp = DATA_FILE.with_suffix(DATA_FILE.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, DATA_FILE)

def import_data(data):
    """Remplace tout le portefeuille. Un fichier en place inexploitable est d'abord copié à côté :
    si la copie échoue, l'import échoue et l'original reste intact. Une copie plutôt qu'un
    renommage : à aucun moment DATA_FILE n'est absent, ce qui passerait pour un premier lancement.
    Retourne le nom de la copie, ou None s'il n'y avait rien à mettre de côté."""
    kept = None
    try:
        load_data()
    except DataFileError:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        kept = DATA_FILE.with_name(f"{DATA_FILE.stem}.unreadable-{stamp}.json")
        n = 1
        while kept.exists():
            n += 1
            kept = DATA_FILE.with_name(f"{DATA_FILE.stem}.unreadable-{stamp}-{n}.json")
        shutil.copy2(DATA_FILE, kept)
    save_data(data, replace_unreadable=True)
    return kept.name if kept else None

def normalize_quote(price, currency):
    """(prix, devise) bruts Yahoo → (prix, devise en minuscules). GBp (pence) → livres."""
    if currency == "GBp":
        price /= 100
        currency = "GBP"
    return {"price": price, "currency": currency.lower() if currency else None}

def fetch_yahoo(tickers):
    result = {}
    if not tickers: return result
    try:
        import yfinance as yf
        for t in tickers:
            try:
                info = yf.Ticker(t).fast_info
                p = info.get("lastPrice") or info.get("regularMarketPrice")
                if p:
                    result[t] = normalize_quote(float(p), info.get("currency"))
            except: pass
        if result:
            print(f"  yfinance: {len(result)}/{len(tickers)}")
            return result
    except ImportError:
        print("  yfinance absent — tentative directe Yahoo")
    try:
        ctx = ssl.create_default_context()
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar),
            urllib.request.HTTPSHandler(context=ctx))
        H = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:124.0) Gecko/20100101 Firefox/124.0",
             "Accept": "text/html,*/*;q=0.8", "Accept-Language": "fr-FR,fr;q=0.9"}
        opener.open(urllib.request.Request("https://finance.yahoo.com/", headers=H), timeout=10)
        crumb = opener.open(urllib.request.Request(
            "https://query1.finance.yahoo.com/v1/test/getcrumb",
            headers={**H, "Referer": "https://finance.yahoo.com/"}), timeout=10).read().decode().strip()
        if crumb and len(crumb) < 60:
            url = ("https://query1.finance.yahoo.com/v7/finance/quote"
                   f"?symbols={urllib.parse.quote(','.join(tickers))}"
                   f"&crumb={urllib.parse.quote(crumb)}&fields=regularMarketPrice,currency")
            data = json.loads(opener.open(urllib.request.Request(
                url, headers={**H, "Referer": "https://finance.yahoo.com/"}), timeout=10).read())
            for q in data.get("quoteResponse", {}).get("result", []):
                s, p = q.get("symbol", ""), q.get("regularMarketPrice")
                if not (s and p): continue
                currency = q.get("currency")
                # Londres cote en GBP, GBp ou USD : sans devise, le prix peut être 100 fois trop
                # élevé. Il n'est pas enregistré, la position garde son dernier prix (« stale »).
                if not currency and s.upper().endswith(".L"):
                    print(f"  Yahoo: {s} ignored, no currency returned")
                    continue
                result[s] = normalize_quote(float(p), currency)
            print(f"  Yahoo crumb: {len(result)}/{len(tickers)}")
    except Exception as e:
        print(f"  Yahoo error: {e}")
    return result

def fetch_coingecko(ids, currency='eur'):
    result = {}
    if not ids: return result
    try:
        ctx = ssl.create_default_context()
        url = f"https://api.coingecko.com/api/v3/simple/price?ids={','.join(ids)}&vs_currencies={currency}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        data = json.loads(urllib.request.urlopen(req, timeout=10, context=ctx).read())
        for cid, prices in data.items():
            if currency in prices: result[cid] = prices[currency]
        print(f"  CoinGecko: {len(result)}/{len(ids)}")
    except Exception as e:
        print(f"  CoinGecko error: {e}")
    return result

def fetch_fx_rates():
    """Récupère les taux de change du jour via Yahoo Finance."""
    pairs = {'eurusd': 'EURUSD=X', 'eurchf': 'EURCHF=X', 'usdchf': 'USDCHF=X',
             'eurgbp': 'EURGBP=X', 'eurjpy': 'EURJPY=X', 'eurhkd': 'EURHKD=X', 'eurcny': 'EURCNY=X'}
    result = {}
    try:
        import yfinance as yf
        for key, ticker in pairs.items():
            try:
                info = yf.Ticker(ticker).fast_info
                p = info.get("lastPrice") or info.get("regularMarketPrice")
                if p: result[key] = float(p)
            except: pass
        if result:
            print(f"  FX rates: {result}")
            return result
    except ImportError: pass
    try:
        ctx = ssl.create_default_context()
        tickers_str = ','.join(pairs.values())
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar),
            urllib.request.HTTPSHandler(context=ctx))
        H = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:124.0) Gecko/20100101 Firefox/124.0",
             "Accept": "text/html,*/*;q=0.8"}
        opener.open(urllib.request.Request("https://finance.yahoo.com/", headers=H), timeout=10)
        crumb = opener.open(urllib.request.Request(
            "https://query1.finance.yahoo.com/v1/test/getcrumb",
            headers={**H, "Referer": "https://finance.yahoo.com/"}), timeout=10).read().decode().strip()
        if crumb and len(crumb) < 60:
            url = (f"https://query1.finance.yahoo.com/v7/finance/quote"
                   f"?symbols={urllib.parse.quote(tickers_str)}"
                   f"&crumb={urllib.parse.quote(crumb)}&fields=regularMarketPrice")
            data = json.loads(opener.open(urllib.request.Request(
                url, headers={**H, "Referer": "https://finance.yahoo.com/"}), timeout=10).read())
            rev = {v: k for k, v in pairs.items()}
            for q in data.get("quoteResponse", {}).get("result", []):
                s, p = q.get("symbol", ""), q.get("regularMarketPrice")
                if s in rev and p: result[rev[s]] = float(p)
            print(f"  FX rates (crumb): {result}")
    except Exception as e:
        print(f"  FX rates error: {e}")
    return result


def fetch_fx_rate_at(base, target, date):
    """
    Récupère le taux historique base → target à la date donnée via Frankfurter.
    - base, target : codes devise 3 lettres ('USD', 'EUR', 'CHF'). Acceptés en
      minuscules aussi, normalisés en majuscules pour l'appel API.
    - date : str au format ISO 'YYYY-MM-DD' (garanti par l'UI depuis brief #0).
    Retourne un dict :
    - succès : {"ok": True, "rate": float, "source": "ok" | "auto"}
    - échec  : {"ok": False, "error": str}
    """
    if not date:
        return {"ok": False, "error": "date manquante"}
    BASE   = base.upper()
    TARGET = target.upper()
    if BASE == TARGET:
        return {"ok": True, "rate": 1.0, "source": "auto"}
    try:
        url = f"https://api.frankfurter.dev/v1/{date}?base={BASE}&symbols={TARGET}"
        req = urllib.request.Request(url, headers={"User-Agent": "portefeuille-tracker/2.19"})
        ctx = ssl.create_default_context()
        raw  = urllib.request.urlopen(req, timeout=10, context=ctx).read()
        data = json.loads(raw)
        if "message" in data:
            return {"ok": False, "error": data["message"]}
        rates = data.get("rates", {})
        if TARGET in rates:
            return {"ok": True, "rate": float(rates[TARGET]), "source": "ok"}
        return {"ok": False, "error": "réponse Frankfurter inattendue"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def parse_crypto_ticker(t):
    """Décompose un ticker crypto 'id:devise' → (id, devise) ou (None, None)."""
    if not t or not isinstance(t, str) or ":" not in t:
        return None, None
    parts = t.split(":")
    if len(parts) != 2:
        return None, None
    cid, cur = parts[0].strip(), parts[1].strip().lower()
    if not cid or cur not in ("eur", "usd", "chf", "gbp", "jpy", "hkd", "cny"):
        return None, None
    return cid, cur


# Coût moyen au fil des mouvements — miroir de lotCost, lotFxOk, costRun et calcPos (static/app.js),
# à modifier dans les deux fichiers : mêmes noms de valeurs, même ordre des opérations.
def lot_cost(lot):
    return (lot.get('qty') or 0) * (lot.get('price') or 0) + (lot.get('fees') or 0)

def lot_fx_ok(lot):
    # Un lot de coût nul n'a besoin d'aucun taux. Sinon test sur fxRateSource, JAMAIS sur fxRate.
    return lot_cost(lot) == 0 or lot.get('fxRateSource') in ('ok', 'auto', 'manual')

def cost_run(lots, sales):
    """Parcours unique des lots et des ventes par date croissante : à date égale les lots d'abord,
    les mouvements sans date en dernier. `balance` (solde glissant) n'est jamais remis à zéro ; `stock`
    l'est sous QTY_EPS en même temps que son coût. Une brèche annule le coût du jour et de la suite."""
    no_date = "\uffff"
    moves = ([(l.get('date') or no_date, 0, l) for l in lots]
             + [(t.get('sellDate') or no_date, 1, t) for t in sales])
    moves.sort(key=lambda m: m[:2])
    balance = solde_min = 0
    breach_date = None
    breach, fx_ok = False, True
    stock = cost = cost_base = 0
    avg = avg_base = None
    by_date = {}
    for day, is_sale, m in moves:
        if not is_sale:
            q, c = m.get('qty') or 0, lot_cost(m)
            balance += q; stock += q; cost += c
            if not lot_fx_ok(m):
                fx_ok = False
            if c != 0:
                cost_base += c * (m.get('fxRate') or 0)
            if stock > QTY_EPS:
                avg, avg_base = cost / stock, cost_base / stock
            continue
        q = m.get('qSold') or 0
        balance -= q
        solde_min = min(solde_min, balance)
        if balance < -QTY_EPS and not breach:
            breach, breach_date = True, m.get('sellDate') or None
        if m.get('sellDate'):
            if breach or not fx_ok or avg_base is None:
                by_date[day] = None
            else:
                by_date.setdefault(day, avg_base)
        if breach:
            continue
        cost -= q * (avg or 0); cost_base -= q * (avg_base or 0); stock -= q
        if stock < QTY_EPS:
            stock = cost = cost_base = 0
    has = any((l.get('qty') or 0) > 0 for l in lots)
    known = has and not breach
    return {'solde_min': solde_min, 'breach_date': breach_date, 'breach': breach,
            'wac': avg if known else None,
            'wac_base': avg_base if known and fx_ok else None,
            'invested_remaining': cost_base if known and fx_ok else None,
            'wac_base_at': lambda date: by_date.get(date) if date else None}

def calc_pos(p, trades, display_cur, fx):
    """Miroir de calcPos JS. Valeurs NON arrondies (arrondi à l'écriture CSV). invested_remaining et
    wac_base sont déjà en devise de reporting ; valo est en devise native."""
    purchases = p.get('purchases', [])
    linked = [t for t in trades if t.get('posId') == p.get('id')]
    run = cost_run(purchases, linked)
    tq = sum((l.get('qty') or 0) for l in purchases)
    remaining = tq - sum((t.get('qSold') or 0) for t in linked)
    live = p.get('livePrice')
    unavail = run['breach'] or remaining < -QTY_EPS
    valo = None if unavail else (max(remaining, 0) * live if live else 0)
    valo_base = (convert_fx(valo, p['currency'], display_cur, fx)
                 if valo is not None and p.get('currency') else None)
    invested = run['invested_remaining']
    gp = valo_base - invested if valo_base is not None and invested is not None else None
    evol = gp / invested if gp is not None and invested > 0 else None
    return {**run, 'tq': tq, 'remaining': remaining, 'live': live,
            'valo': valo, 'valo_base': valo_base, 'gp': gp, 'evol': evol}

def dividend_amount(div):
    """Miroir de divAmountOpt JS : montant en devise Options, None si le taux n'est pas valide."""
    rate = div.get('fxRate')
    if rate is None or div.get('fxRateSource') not in ('ok', 'auto', 'manual'):
        return None
    return (div.get('amount') or 0) * rate

def dividend_rows(data, display_cur):
    """Lignes de securities_dividends.csv. Identité lue sur la position, vide si elle n'existe plus."""
    pos_by_id = {p.get('id'): p for p in data.get('cto', [])}
    rows = []
    for d in data.get('ctoDivs', []):
        pos, amount = pos_by_id.get(d.get('posId'), {}), dividend_amount(d)
        rows.append({
            "id": d.get('id', ""), "pos_id": d.get('posId', ""),
            "name": pos.get('name', ""), "ticker": pos.get('ticker', ""), "isin": pos.get('isin', ""),
            "currency": d.get('currency') or "", "payment_date": d.get('date', ""), "amount": d.get('amount', ""),
            "fx_rate": d.get('fxRate') if d.get('fxRate') is not None else "",
            "fx_rate_source": d.get('fxRateSource') or "",
            f"amount_{display_cur.upper()}": round(amount, 2) if amount is not None else "",
        })
    return rows

def convert_fx(amount, from_cur, to_cur, fx):
    """Miroir de convert (static/app.js) aux taux du jour `fx` = data['fxRates']."""
    if amount is None or from_cur == to_cur: return amount
    f, t = from_cur.lower(), to_cur.lower()
    if t == 'eur':
        if f == 'usd': return amount / fx['eurusd'] if fx.get('eurusd') else None
        if f == 'chf': return amount / fx['eurchf'] if fx.get('eurchf') else None
        if f == 'gbp': return amount / fx['eurgbp'] if fx.get('eurgbp') else None
        if f == 'jpy': return amount / fx['eurjpy'] if fx.get('eurjpy') else None
        if f == 'hkd': return amount / fx['eurhkd'] if fx.get('eurhkd') else None
        if f == 'cny': return amount / fx['eurcny'] if fx.get('eurcny') else None
    if t == 'usd':
        if f == 'eur': return amount * fx['eurusd'] if fx.get('eurusd') else None
        if f == 'chf': return amount / fx['usdchf'] if fx.get('usdchf') else None
        if f == 'gbp': return amount / fx['eurgbp'] * fx['eurusd'] if (fx.get('eurgbp') and fx.get('eurusd')) else None
        if f == 'jpy': return amount / fx['eurjpy'] * fx['eurusd'] if (fx.get('eurjpy') and fx.get('eurusd')) else None
        if f == 'hkd': return amount / fx['eurhkd'] * fx['eurusd'] if (fx.get('eurhkd') and fx.get('eurusd')) else None
        if f == 'cny': return amount / fx['eurcny'] * fx['eurusd'] if (fx.get('eurcny') and fx.get('eurusd')) else None
    if t == 'chf':
        if f == 'eur': return amount * fx['eurchf'] if fx.get('eurchf') else None
        if f == 'usd': return amount * fx['usdchf'] if fx.get('usdchf') else None
        if f == 'gbp': return amount / fx['eurgbp'] * fx['eurchf'] if (fx.get('eurgbp') and fx.get('eurchf')) else None
        if f == 'jpy': return amount / fx['eurjpy'] * fx['eurchf'] if (fx.get('eurjpy') and fx.get('eurchf')) else None
        if f == 'hkd': return amount / fx['eurhkd'] * fx['eurchf'] if (fx.get('eurhkd') and fx.get('eurchf')) else None
        if f == 'cny': return amount / fx['eurcny'] * fx['eurchf'] if (fx.get('eurcny') and fx.get('eurchf')) else None
    if t == 'gbp':
        if f == 'eur': return amount * fx['eurgbp'] if fx.get('eurgbp') else None
        if f == 'usd': return amount / fx['eurusd'] * fx['eurgbp'] if (fx.get('eurusd') and fx.get('eurgbp')) else None
        if f == 'chf': return amount / fx['eurchf'] * fx['eurgbp'] if (fx.get('eurchf') and fx.get('eurgbp')) else None
        if f == 'jpy': return amount / fx['eurjpy'] * fx['eurgbp'] if (fx.get('eurjpy') and fx.get('eurgbp')) else None
        if f == 'hkd': return amount / fx['eurhkd'] * fx['eurgbp'] if (fx.get('eurhkd') and fx.get('eurgbp')) else None
        if f == 'cny': return amount / fx['eurcny'] * fx['eurgbp'] if (fx.get('eurcny') and fx.get('eurgbp')) else None
    if t == 'jpy':
        if f == 'eur': return amount * fx['eurjpy'] if fx.get('eurjpy') else None
        if f == 'usd': return amount / fx['eurusd'] * fx['eurjpy'] if (fx.get('eurusd') and fx.get('eurjpy')) else None
        if f == 'chf': return amount / fx['eurchf'] * fx['eurjpy'] if (fx.get('eurchf') and fx.get('eurjpy')) else None
        if f == 'gbp': return amount / fx['eurgbp'] * fx['eurjpy'] if (fx.get('eurgbp') and fx.get('eurjpy')) else None
        if f == 'hkd': return amount / fx['eurhkd'] * fx['eurjpy'] if (fx.get('eurhkd') and fx.get('eurjpy')) else None
        if f == 'cny': return amount / fx['eurcny'] * fx['eurjpy'] if (fx.get('eurcny') and fx.get('eurjpy')) else None
    if t == 'hkd':
        if f == 'eur': return amount * fx['eurhkd'] if fx.get('eurhkd') else None
        if f == 'usd': return amount / fx['eurusd'] * fx['eurhkd'] if (fx.get('eurusd') and fx.get('eurhkd')) else None
        if f == 'chf': return amount / fx['eurchf'] * fx['eurhkd'] if (fx.get('eurchf') and fx.get('eurhkd')) else None
        if f == 'gbp': return amount / fx['eurgbp'] * fx['eurhkd'] if (fx.get('eurgbp') and fx.get('eurhkd')) else None
        if f == 'jpy': return amount / fx['eurjpy'] * fx['eurhkd'] if (fx.get('eurjpy') and fx.get('eurhkd')) else None
        if f == 'cny': return amount / fx['eurcny'] * fx['eurhkd'] if (fx.get('eurcny') and fx.get('eurhkd')) else None
    if t == 'cny':
        if f == 'eur': return amount * fx['eurcny'] if fx.get('eurcny') else None
        if f == 'usd': return amount / fx['eurusd'] * fx['eurcny'] if (fx.get('eurusd') and fx.get('eurcny')) else None
        if f == 'chf': return amount / fx['eurchf'] * fx['eurcny'] if (fx.get('eurchf') and fx.get('eurcny')) else None
        if f == 'gbp': return amount / fx['eurgbp'] * fx['eurcny'] if (fx.get('eurgbp') and fx.get('eurcny')) else None
        if f == 'jpy': return amount / fx['eurjpy'] * fx['eurcny'] if (fx.get('eurjpy') and fx.get('eurcny')) else None
        if f == 'hkd': return amount / fx['eurhkd'] * fx['eurcny'] if (fx.get('eurhkd') and fx.get('eurcny')) else None
    return None

def export_files(data):
    """Contenu de l'export : nom de fichier CSV → bytes. Sans HTTP ni ZIP (handle_export)."""
    fx          = data.get('fxRates', {})
    display_cur = data.get('settings', {}).get('currency', 'eur')

    # ── Helpers ───────────────────────────────────────────────────────────

    def make_csv(headers, rows):
        """Sérialise headers + rows en bytes UTF-8 (séparateur virgule)."""
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=headers,
                                extrasaction="ignore", restval="",
                                lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        return buf.getvalue().encode("utf-8")

    def build_live_rows(positions, id_fields, headers, trades):
        """
        Génère les lignes position / achat / séparateur pour un onglet live.
        id_fields : colonnes identitaires répétées sur les lignes 'achat'.
        trades : cessions du même onglet (posId) pour dériver remaining/wacBase.
        """
        # totI pour weight_pct : Σ invested_remaining des positions valorisées
        # (livePrice ET wacBase disponibles = invested_remaining non None), déjà en
        # devise de reporting — PAS de convert_fx (piège §4.10 / cf. priced JS).
        # [v3.4] totV pour valuation_weight_pct : cumulé dans la MÊME boucle et sous le
        # MÊME filtre que totI (miroir du `priced` JS) — jamais une seconde forme de filtre.
        # Une ligne qui passe le filtre avec valo_base None n'entre pas dans totV.
        totI = 0.0
        totV = 0.0
        for pos in positions:
            c = calc_pos(pos, trades, display_cur, fx)
            if pos.get('livePrice') and c['invested_remaining'] is not None:
                totI += c['invested_remaining']
                if c['valo_base'] is not None:
                    totV += c['valo_base']

        E = ""  # cellule vide
        empty_row = {h: E for h in headers}
        rows = []
        for pos in positions:
            calc  = calc_pos(pos, trades, display_cur, fx)
            ident = {k: pos.get(k, E) for k in id_fields}
            if 'classe' in ident:
                ident['class'] = ident.pop('classe')

            inv_rem   = calc['invested_remaining']
            valo_base = calc['valo_base']
            # Appartenance au périmètre (miroir du `priced` JS), évaluée une seule fois
            # pour les deux poids — garde des dénominateurs : > 0, jamais le test de véracité.
            in_scope = bool(pos.get('livePrice')) and inv_rem is not None
            # weight_pct : part de la ligne dans l'investi (écran : « % Inv. »)
            if in_scope and totI > 0:
                rep = round(inv_rem / totI * 100, 1)
            else:
                rep = E
            # [v3.4] valuation_weight_pct : part de la ligne dans la valorisation (écran :
            # « % Val. ») — numérateur = exactement ce que totV a cumulé.
            if in_scope and valo_base is not None and totV > 0:
                rep_v = round(valo_base / totV * 100, 1)
            else:
                rep_v = E

            # Ligne "position"
            rows.append({
                **ident,
                "row_type":               "position",
                "qty_total":              calc['tq'],
                "qty_remaining":          calc['remaining'],
                "wac":                    round(calc['wac'], 2) if calc['wac'] is not None else E,
                "wac_base":               round(calc['wac_base'], 4) if calc['wac_base'] is not None else E,
                "wac_base_currency":      display_cur if calc['wac_base'] is not None else E,
                "invested_remaining":     round(inv_rem, 2) if inv_rem is not None else E,
                "live_price":             round(calc['live'], 2) if calc['live'] is not None else E,
                "valuation":              round(valo_base, 2) if valo_base is not None else E,
                "change_pct":             round(calc['evol'] * 100, 1) if calc['evol'] is not None else E,
                "pnl":                    round(calc['gp'], 2) if calc['gp'] is not None else E,
                "weight_pct":             rep,
                "valuation_weight_pct":   rep_v,
                "price_source":           pos.get('priceSource', E),
                "price_date":             pos.get('priceDate',   E),
                "purchase_date":          E, "purchase_qty":            E,
                "purchase_price":         E, "purchase_fees":           E,
                "purchase_fx_rate":       E, "purchase_fx_rate_source": E,
                "purchase_total_invested": E, "purchase_lot_avg_cost":        E,
                "purchase_type":          E,
                "qty_staking":            sum((pu.get('qty') or 0) for pu in pos.get('purchases') or []
                                              if pu.get('kind') == 'staking'),
            })

            # Lignes "achat" (une par entrée purchases)
            for pu in pos.get('purchases') or []:
                qty   = pu.get('qty')   or 0
                price = pu.get('price') or 0
                fees  = pu.get('fees')  or 0
                pu_ti  = round(qty * price + fees, 2)
                lot_avg_cost = round(pu_ti / qty, 2) if qty else E
                rows.append({
                    **ident,
                    "row_type":               "purchase",
                    "qty_total":              E, "qty_remaining":   E,
                    "wac":                    E, "wac_base":        E,
                    "wac_base_currency":      E, "invested_remaining": E,
                    "live_price":             E, "valuation":       E,
                    "change_pct":             E, "pnl":             E,
                    "weight_pct":             E, "valuation_weight_pct": E,
                    "price_source":           E, "price_date":       E,
                    "purchase_date":          pu.get('date',  E),
                    "purchase_qty":           pu.get('qty',   E),
                    "purchase_price":         pu.get('price', E),
                    "purchase_fees":          pu.get('fees',  E),
                    "purchase_fx_rate":       pu.get('fxRate') if pu.get('fxRate') is not None else E,
                    "purchase_fx_rate_source": pu.get('fxRateSource') if pu.get('fxRateSource') is not None else E,
                    "purchase_total_invested": pu_ti,
                    "purchase_lot_avg_cost":       lot_avg_cost,
                    "purchase_type":          "staking" if pu.get('kind') == 'staking' else "buy",
                    "qty_staking":            E,
                })

            # Ligne séparatrice (toutes cellules vides)
            rows.append(dict(empty_row))

        return rows

    # ── 1. CTO live ───────────────────────────────────────────────────────
    HEADERS_CTO_LIVE = [
        "row_type", "id", "name", "isin", "ticker", "broker", "class", "currency",
        "qty_total", "qty_remaining", "wac", "wac_base", "wac_base_currency",
        "invested_remaining", "live_price", "valuation", "change_pct", "pnl",
        "weight_pct", "valuation_weight_pct", "price_source", "price_date",
        "purchase_date", "purchase_qty", "purchase_price", "purchase_fees",
        "purchase_fx_rate", "purchase_fx_rate_source",
        "purchase_total_invested", "purchase_lot_avg_cost",
    ]
    CTO_ID = ["id", "name", "ticker", "isin", "broker", "classe", "currency"]
    cto_live_rows = build_live_rows(data.get('cto', []), CTO_ID, HEADERS_CTO_LIVE, data.get('ctoTrades', []))

    # ── 2. Crypto live ────────────────────────────────────────────────────
    HEADERS_CRYPTO_LIVE = [
        "row_type", "id", "name", "ticker", "currency",
        "qty_total", "qty_remaining", "wac", "wac_base", "wac_base_currency",
        "invested_remaining", "live_price", "valuation", "change_pct", "pnl",
        "weight_pct", "valuation_weight_pct", "price_source", "price_date",
        "purchase_date", "purchase_qty", "purchase_price", "purchase_fees",
        "purchase_fx_rate", "purchase_fx_rate_source",
        "purchase_total_invested", "purchase_lot_avg_cost",
        "purchase_type", "qty_staking",   # crypto seulement (ignorées par make_csv côté CTO)
    ]
    CRYPTO_ID = ["id", "name", "ticker", "currency"]
    crypto_live_rows = build_live_rows(data.get('crypto', []), CRYPTO_ID, HEADERS_CRYPTO_LIVE, data.get('cryptoTrades', []))

    # ── 3 & 4. Sorties CTO + Crypto (qBought exclu ; isin absent de crypto) ──
    CCY = display_cur.upper()
    SORTIES_OPT_HEADERS = [f"total_buy_{CCY}", f"total_sell_{CCY}", f"pnl_{CCY}", "pnl_pct"]

    def calc_sortie_opts(t, pos):
        """[v3.0] Coût de base DATÉ calculé à l'export : wb = pos.wac_base_at(sellDate),
        déjà en devise de reporting (plus de wacBaseAtSale figé ni de convert). pos est le
        résultat calc_pos de la position d'origine, ou None si orpheline (posId sans position).
        tb = qSold × wb ; None si wb indisponible (orpheline, aucun lot ≤ sellDate, vente au-delà du stock, lot non
        résolu, sellDate absente). Totaux Options disponibles seulement si fxRateSell résolu
        ET wb non None (double condition, miroir de calcTradeOptions JS — pas seulement fxRateSell)."""
        q_sold, price_sell = t.get('qSold') or 0, t.get('priceSell') or 0
        fees_sell = t.get('feesSell') or 0
        wb = pos['wac_base_at'](t.get('sellDate')) if pos else None
        ts = q_sold * price_sell - fees_sell if (q_sold > 0 and price_sell > 0) else 0
        tb = q_sold * wb if wb is not None else None
        fx_sell = t.get('fxRateSell')
        resolved = fx_sell is not None and t.get('fxRateSellSource') != 'ko'
        if resolved and tb is not None:
            total_buy  = round(tb, 2)
            total_sell = round(ts * fx_sell, 2)
            pnl        = round(total_sell - total_buy, 2)
            pct        = round(pnl / total_buy * 100, 1) if total_buy > 0 else ""
        else:
            total_buy = total_sell = pnl = pct = ""
        return {f"total_buy_{CCY}": total_buy, f"total_sell_{CCY}": total_sell,
                f"pnl_{CCY}": pnl, "pnl_pct": pct}

    HEADERS_CTO_SORTIES = [
        "id", "name", "ticker", "isin", "currency", "pos_id",
        "avg_cost_at_sale",
        "sellDate", "qSold", "priceSell", "feesSell", "fxRateSell", "fxRateSellSource",
    ] + SORTIES_OPT_HEADERS
    HEADERS_CRYPTO_SORTIES = [
        "id", "name", "currency", "pos_id",
        "avg_cost_at_sale",
        "sellDate", "qSold", "priceSell", "feesSell", "fxRateSell", "fxRateSellSource",
    ] + SORTIES_OPT_HEADERS

    def sortie_row(t, pos, ident=None):
        """[v3.0] Ligne cession. pos = résultat calc_pos de la position d'origine (ou None si
        orpheline). pos_id vide si orpheline ; avg_cost_at_sale = wac_base_at(sellDate) CALCULÉ
        à l'export (devise de reporting), vide si indisponible (orpheline, aucun lot ≤ sellDate, stock négatif,
        lot non résolu, sellDate absente). Ne lit JAMAIS wacBaseAtSale/wacBaseCurrency (supprimés)."""
        wb = pos['wac_base_at'](t.get('sellDate')) if pos else None
        r = {
            "id":        t.get("id", ""),
            # Identité dérivée, miroir de renderES : la position vivante (ident) fait foi,
            # la copie figée sur la cession n'est qu'un fallback (position supprimée).
            "name":      (ident or {}).get("name")   or t.get("name", ""),
            "ticker":    (ident or {}).get("ticker") or t.get("ticker", ""),
            "isin":      (ident or {}).get("isin")   or t.get("isin", ""),
            "currency":  t.get("currency", ""),
            "pos_id":    t.get("posId") if t.get("posId") is not None else "",
            "avg_cost_at_sale":  round(wb, 4) if wb is not None else "",
            "sellDate":  t.get("sellDate", ""),
            "qSold":     t.get("qSold", ""),
            "priceSell": t.get("priceSell", ""),
            "feesSell":  t.get("feesSell", ""),
            "fxRateSell":       t.get("fxRateSell") if t.get("fxRateSell") is not None else "",
            "fxRateSellSource": t.get("fxRateSellSource") or "",
        }
        r.update(calc_sortie_opts(t, pos))
        return r

    # [v3.0] Lookup id → calc_pos(position) par scope, construit avant la boucle : fournit
    # l'accesseur daté wac_base_at à sortie_row. .get(posId) → None si orpheline (posId sans position).
    cto_pos_by_id    = {p.get('id'): calc_pos(p, data.get('ctoTrades', []), display_cur, fx)    for p in data.get('cto', [])}
    crypto_pos_by_id = {p.get('id'): calc_pos(p, data.get('cryptoTrades', []), display_cur, fx) for p in data.get('crypto', [])}
    # Lookups d'IDENTITÉ (positions brutes) — distincts des lookups de CALCUL ci-dessus,
    # qui contiennent le résultat de calc_pos et non les champs name/isin/ticker.
    cto_ident_by_id    = {p.get('id'): p for p in data.get('cto', [])}
    crypto_ident_by_id = {p.get('id'): p for p in data.get('crypto', [])}
    cto_sorties_rows    = [sortie_row(t, cto_pos_by_id.get(t.get('posId')),    cto_ident_by_id.get(t.get('posId')))    for t in data.get('ctoTrades', [])]
    crypto_sorties_rows = [sortie_row(t, crypto_pos_by_id.get(t.get('posId')), crypto_ident_by_id.get(t.get('posId'))) for t in data.get('cryptoTrades', [])]

    # ── 5. Historique ─────────────────────────────────────────────────────
    # currency injectée depuis settings ; classes aplati en class_<clé> (union triée)
    historique = data.get('historique', [])
    all_class_keys = sorted({k for h in historique for k in (h.get('classes') or {})})
    HEADERS_HISTO  = ["year", "currency", "fxRate", "fxRateSource", "securities", "crypto", "total"] + [f"class_{k}" for k in all_class_keys]
    histo_rows = []
    for h in historique:
        row = {
            "year":         h.get('year',         ""),
            "currency":     h.get('currency', display_cur),
            "fxRate":       h.get('fxRate',       ""),
            "fxRateSource": h.get('fxRateSource', ""),
            "securities":   h.get('securities',   ""),
            "crypto":       h.get('crypto',       ""),
            "total":        h.get('total',        ""),
        }
        classes = h.get('classes') or {}
        for k in all_class_keys:
            row[f"class_{k}"] = classes.get(k, "")
        histo_rows.append(row)

    # ── 6. Summary (KPIs consolidés, devise Options) ─────────────────────────
    def consolidated_totals(positions, trades):
        """KPIs consolidés v2.0 (§4.10 Securities) : positions valorisées
        (livePrice ET wacBase → invested_remaining non None). invested_remaining
        déjà en devise de reporting (PAS de convert_fx). Valorisation None si une position du périmètre
        n'est pas convertible au taux du jour, comme à l'écran (miroir de valoKnown JS)."""
        inv = val = 0.0
        known = True
        for pos in positions:
            c = calc_pos(pos, trades, display_cur, fx)
            if not (pos.get('livePrice') and c['invested_remaining'] is not None):
                continue
            inv += c['invested_remaining']
            if c['valo_base'] is not None:
                val += c['valo_base']
            elif c['valo'] != 0:
                known = False
        return round(inv, 2), round(val, 2) if known else None

    def realized_pnl(trades, pos_by_id):
        """Σ pnl_<CCY> (= gpOpt) des cessions complètes — même condition que calc_sortie_opts
        (fxRateSell résolu ET avg_cost_at_sale daté disponible). pos_by_id : lookup id → calc_pos
        du scope, pour résoudre la position (ou None si orpheline) et son coût de base daté."""
        total = 0.0
        for t in trades:
            v = calc_sortie_opts(t, pos_by_id.get(t.get('posId')))[f"pnl_{CCY}"]
            if v != "":
                total += v
        return round(total, 2)

    sec_inv, sec_val = consolidated_totals(data.get('cto', []),    data.get('ctoTrades', []))
    cry_inv, cry_val = consolidated_totals(data.get('crypto', []), data.get('cryptoTrades', []))

    # Miroir de calcDivKpis (KPI Dividends) : somme des montants convertibles, orphelins compris.
    dividends = sum(a for a in map(dividend_amount, data.get('ctoDivs', [])) if a is not None)

    def pnl_or_blank(val, inv):
        return round(val - inv, 2) if val is not None else ""

    all_known = sec_val is not None and cry_val is not None

    HEADERS_SUMMARY = ["metric", "value", "currency"]
    summary_rows = [
        {"metric": "total_valuation",        "value": round(sec_val + cry_val, 2) if all_known else "", "currency": CCY},
        {"metric": "securities_invested",     "value": sec_inv, "currency": CCY},
        {"metric": "securities_valuation",    "value": sec_val if sec_val is not None else "", "currency": CCY},
        {"metric": "securities_pnl",          "value": pnl_or_blank(sec_val, sec_inv), "currency": CCY},
        {"metric": "securities_realized_pnl", "value": realized_pnl(data.get('ctoTrades', []), cto_pos_by_id), "currency": CCY},
        {"metric": "cryptos_invested",        "value": cry_inv, "currency": CCY},
        {"metric": "cryptos_valuation",       "value": cry_val if cry_val is not None else "", "currency": CCY},
        {"metric": "cryptos_pnl",             "value": pnl_or_blank(cry_val, cry_inv), "currency": CCY},
        {"metric": "cryptos_realized_pnl",    "value": realized_pnl(data.get('cryptoTrades', []), crypto_pos_by_id),"currency": CCY},
        {"metric": "securities_dividends",    "value": round(float(dividends), 2), "currency": CCY},
    ]
    HEADERS_DIVIDENDS = ["id", "pos_id", "name", "ticker", "isin", "currency", "payment_date",
                         "amount", "fx_rate", "fx_rate_source", f"amount_{CCY}"]

    return {
        "securities_live.csv":      make_csv(HEADERS_CTO_LIVE,       cto_live_rows),
        "cryptos_live.csv":         make_csv(HEADERS_CRYPTO_LIVE,    crypto_live_rows),
        "securities_sales.csv":     make_csv(HEADERS_CTO_SORTIES,    cto_sorties_rows),
        "cryptos_sales.csv":        make_csv(HEADERS_CRYPTO_SORTIES, crypto_sorties_rows),
        "history.csv":              make_csv(HEADERS_HISTO,          histo_rows),
        "summary.csv":              make_csv(HEADERS_SUMMARY,        summary_rows),
        "securities_dividends.csv": make_csv(HEADERS_DIVIDENDS,      dividend_rows(data, display_cur)),
    }

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args): pass

    def send_json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", len(body))
        self.end_headers(); self.wfile.write(body)

    def send_html(self, html):
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", len(body))
        self.end_headers(); self.wfile.write(body)

    def serve_static(self, filename):
        # Garde anti-traversée : le chemin est résolu (`..`, liens symboliques,
        # chemin absolu qui écraserait STATIC_DIR via l'opérateur /) puis vérifié
        # sous STATIC_DIR. Hors périmètre ou cible non-fichier → 404 nu, sans
        # message distinguant les deux cas.
        static_root = STATIC_DIR.resolve()
        try:
            filepath = (static_root / filename).resolve()
        except OSError:
            self.send_response(404); self.end_headers(); return
        if not filepath.is_relative_to(static_root) or not filepath.is_file():
            self.send_response(404); self.end_headers(); return
        ext = filepath.suffix.lower()
        content_types = {
            ".html":  "text/html; charset=utf-8",
            ".css":   "text/css; charset=utf-8",
            ".js":    "application/javascript; charset=utf-8",
            ".woff2": "font/woff2",
        }
        ct = content_types.get(ext, "application/octet-stream")
        body = filepath.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", len(body))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def request_allowed(self):
        """Réserve /api/* à la page servie par ce serveur. Sans ce contrôle, n'importe quel site
        ouvert dans le navigateur peut écrire dans le portefeuille ou arrêter le serveur.
          - Host : bloque un domaine externe redirigé vers 127.0.0.1 (DNS rebinding) ;
          - Origin : envoyé par les navigateurs sur tout POST venant d'un autre site ;
          - Sec-Fetch-Site : couvre les GET, dont ceux qui écrivent (/api/sync*, /api/quit).
        Un appel hors navigateur (curl, script local) n'envoie pas ces deux derniers : accepté."""
        host = (self.headers.get("Host") or "").lower()
        if host not in (f"localhost:{PORT}", f"127.0.0.1:{PORT}"):
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin.lower() != f"http://{host}":
            return False
        return self.headers.get("Sec-Fetch-Site", "none") in ("same-origin", "none")

    def send_forbidden(self):
        self.send_json({"code": "FORBIDDEN", "error":
            f"Request refused: open the app at http://localhost:{PORT}"}, 403)

    def send_unreadable(self, e):
        self.send_json({"code": "DATA_UNREADABLE", "file": DATA_FILE.name, "detail": str(e),
                        "error": f"{DATA_FILE.name} is unreadable, nothing was saved ({e})"}, 409)

    def do_GET(self):
        if self.path.startswith("/api/") and not self.request_allowed():
            self.send_forbidden(); return
        try:
            if self.path == "/" or self.path == "/index.html":
                self.serve_static("index.html")
            elif self.path.startswith("/static/"):
                filename = self.path[len("/static/"):]
                self.serve_static(filename)
            elif self.path == "/api/data":        self.send_json(load_data())
            elif self.path == "/api/sync":        self.handle_sync("all")
            elif self.path == "/api/sync/cto":    self.handle_sync("cto")
            elif self.path == "/api/sync/crypto":   self.handle_sync("crypto")
            elif self.path == "/api/syncfx/cto":         self.handle_syncfx("cto")
            elif self.path == "/api/syncfx/crypto":       self.handle_syncfx("crypto")
            elif self.path == "/api/syncfx/cto-purchases":    self.handle_syncfx_lots("cto")
            elif self.path == "/api/syncfx/crypto-purchases": self.handle_syncfx_lots("crypto")
            elif self.path == "/api/syncfx/cto-divs":     self.handle_syncfx_divs()
            elif self.path == "/api/syncfx/historique":   self.handle_syncfx_historique()
            elif self.path == "/api/quit":          self.handle_quit()
            elif self.path == "/api/export":        self.handle_export()
            elif self.path == "/docs":              self.serve_static("docs.html")
            else: self.send_response(404); self.end_headers()
        except DataFileError as e:
            print(f"\033[91m✗ GET {self.path} → {DATA_FILE.name} unreadable: {e}\033[0m")
            self.send_unreadable(e)
        except Exception as e:
            print(f"\033[91m✗ GET {self.path} → {e}\033[0m")
            import traceback; traceback.print_exc()
            self.send_json({"error": str(e), "stocks_ok":[],"stocks_fail":[],"crypto_ok":[],"crypto_fail":[],"data":load_data()}, 500)

    def do_POST(self):
        if self.path not in ("/api/data", "/api/import"):
            self.send_response(404); self.end_headers(); return
        if not self.request_allowed():
            self.send_forbidden(); return
        try:
            n = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(n).decode("utf-8"), parse_constant=_reject_constant)
            reason = portfolio_format_error(data)
        except (ValueError, RecursionError) as e:
            reason = str(e)
        if reason:
            self.send_json({"code": "INVALID_DATA", "error": f"Invalid data, nothing was saved ({reason})"}, 400)
            return
        try:
            if self.path == "/api/import":
                self.send_json({"ok": True, "kept": import_data(data)})
            else:
                save_data(data)
                self.send_json({"ok": True})
        except DataFileError as e:
            print(f"\033[91m✗ POST {self.path} → {DATA_FILE.name} unreadable: {e}\033[0m")
            self.send_unreadable(e)
        except OSError as e:
            print(f"\033[91m✗ POST {self.path} → {e}\033[0m")
            self.send_json({"code": "WRITE_FAILED", "error": f"Could not write {DATA_FILE.name} ({e})"}, 500)

    def handle_sync(self, scope="all"):
        data = load_data()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        res = {"stocks_ok": [], "stocks_fail": [], "crypto_ok": [], "crypto_fail": []}

        # [v4.0] Les positions ARCHIVÉES sont exclues de la sync des PRIX : remaining nul rend leur
        # valorisation nulle quel que soit le prix — l'appel serait sans effet et consommerait du
        # quota. Leur dernier livePrice reste figé, sans conséquence sur aucun calcul.
        # ASYMÉTRIE DÉLIBÉRÉE : handle_syncfx_lots ne filtre RIEN (voir sa docstring). Ne pas
        # « aligner par cohérence » les deux endpoints — ils ont des périmètres différents.
        if scope in ("all", "cto"):
            open_cto = [p for p in data.get("cto", []) if p.get("archived") is not True]
            tickers = [p["ticker"] for p in open_cto if p.get("ticker")]
            if tickers:
                yahoo = fetch_yahoo(tickers)
                for pos in open_cto:
                    t = pos.get("ticker", "")
                    if t in yahoo:
                        entry = yahoo[t]
                        pos["livePrice"] = entry["price"]; pos["priceSource"] = "auto"
                        pos["priceDate"] = now; res["stocks_ok"].append(t)
                        currency = entry.get("currency")
                        if currency is not None and pos.get("currency") != currency:
                            pos["currency"] = currency
                    elif t:
                        if pos.get("livePrice"): pos["priceSource"] = "stale"
                        res["stocks_fail"].append(t)

        if scope in ("all", "crypto"):
            # [v4.0] Le filtre des archivées s'applique AVANT le regroupement par devise : une
            # devise portée uniquement par des positions archivées ne produit alors AUCUN appel
            # CoinGecko. L'exclusion réduit le nombre de requêtes — elle ne se contente pas
            # d'ignorer des résultats.
            open_crypto = [p for p in data.get("crypto", []) if p.get("archived") is not True]
            # Grouper les cryptos par devise
            by_cur = {}
            for p in open_crypto:
                cid, cur = parse_crypto_ticker(p.get("ticker") or "")
                if cid and cur:
                    by_cur.setdefault(cur, []).append(cid)
            gecko_all = {}
            for cur, ids in by_cur.items():
                prices = fetch_coingecko(ids, cur)
                for cid, price in prices.items():
                    gecko_all[(cid, cur)] = price
            for pos in open_crypto:
                ticker = pos.get("ticker") or ""
                cid, cur = parse_crypto_ticker(ticker)
                if not ticker:
                    continue
                if not cid:
                    res["crypto_fail"].append(ticker)
                    continue
                key = (cid, cur)
                if key in gecko_all:
                    pos["livePrice"] = gecko_all[key]; pos["priceSource"] = "auto"
                    pos["priceDate"] = now; res["crypto_ok"].append(ticker)
                else:
                    if pos.get("livePrice"): pos["priceSource"] = "stale"
                    res["crypto_fail"].append(ticker)

        fx = fetch_fx_rates()
        if fx: data['fxRates'] = {**data.get('fxRates', {}), **fx}
        save_data(data)
        res["data"] = data
        self.send_json(res)

    def handle_syncfx(self, scope):
        """Sync du taux FX de vente (Frankfurter) pour ctoTrades ou cryptoTrades.
        v2.0 : plus de volet achat. `currency` est structurellement toujours renseignée
        (copiée à la création, création bloquée sinon) — plus de garde-fou devise vide."""
        data = load_data()
        options_cur = data.get("settings", {}).get("currency", "eur")
        trades = data["ctoTrades"] if scope == "cto" else data["cryptoTrades"]
        fx_ok   = []
        fx_fail = []

        for trade in trades:
            trade_id = trade.get("id", "?")
            native = trade.get("currency")
            date = trade.get("sellDate")
            if not date:
                continue
            r = fetch_fx_rate_at(native, options_cur, date)
            if r["ok"]:
                trade["fxRateSell"]       = r["rate"]
                trade["fxRateSellSource"] = r["source"]
                fx_ok.append({"id": trade_id, "rate": r["rate"], "source": r["source"]})
                print(f"  syncfx {scope} [{trade_id}] sell: "
                      f"{native}→{options_cur} @ {date} = {r['rate']} ({r['source']})")
            else:
                fx_fail.append({"id": trade_id, "error": r["error"]})
                print(f"  syncfx {scope} [{trade_id}] sell ✗: {r['error']}")

        save_data(data)
        self.send_json({"fx_ok": fx_ok, "fx_fail": fx_fail, "data": data})

    def handle_syncfx_lots(self, scope):
        """Sync des taux FX historiques (Frankfurter) pour les lots d'achat cto[] ou crypto[].
        Même logique que handle_syncfx mais itère purchases[] au lieu des cessions :
        native = position.currency, date = lot.date. Retraite tous les lots datés, sauf ceux de
        coût nul (staking, titre gratuit), qui n'ont besoin d'aucun taux : ni succès ni échec.

        [v4.0] NE FILTRE JAMAIS sur `archived` — TOUTES les positions, archivées comprises.
        L'exclusion décidée pour handle_sync (prix) est sans risque, la valorisation d'une position
        soldée étant nulle ; la transposer ici serait DESTRUCTRICE DE DONNÉES AFFICHÉES :
        wacBaseAt(T) exige fxRateSource résolu sur TOUS les lots ≤ T. Après un changement de devise
        de reporting — qui invalide tous les lots de toutes les positions — les lots d'une archivée
        resteraient 'ko' indéfiniment, wacBaseAt retournerait null, et le coût de base de TOUTES
        ses cessions disparaîtrait des Sales et des KPI. C'est exactement le préjudice que
        l'archivage existe pour empêcher. La symétrie apparente des deux fonctions (même fichier,
        mêmes paramètres, même itération) rend l'alignement tentant en relecture : ne pas le faire."""
        data = load_data()
        options_cur = data.get("settings", {}).get("currency", "eur")
        positions = data["cto"] if scope == "cto" else data["crypto"]
        fx_ok   = []
        fx_fail = []

        for pos in positions:
            pos_id = pos.get("id", "?")
            native = pos.get("currency")
            for i, lot in enumerate(pos.get("purchases", [])):
                date = lot.get("date")
                if not date or lot_cost(lot) == 0:
                    continue  # lot sans date ou de coût nul : ignoré silencieusement (ni succès ni échec)
                if not native:
                    fx_fail.append({"id": pos_id, "lot": i, "error": "devise non définie"})
                    continue
                r = fetch_fx_rate_at(native, options_cur, date)
                if r["ok"]:
                    lot["fxRate"]       = r["rate"]
                    lot["fxRateSource"] = r["source"]
                    fx_ok.append({"id": pos_id, "lot": i,
                                  "rate": r["rate"], "source": r["source"]})
                    print(f"  syncfx {scope}-purchases [{pos_id}/{i}]: "
                          f"{native}→{options_cur} @ {date} = {r['rate']} ({r['source']})")
                else:
                    fx_fail.append({"id": pos_id, "lot": i, "error": r["error"]})
                    print(f"  syncfx {scope}-purchases [{pos_id}/{i}] ✗: {r['error']}")

        save_data(data)
        self.send_json({"fx_ok": fx_ok, "fx_fail": fx_fail, "data": data})

    def handle_syncfx_divs(self):
        """Sync des taux FX historiques (Frankfurter) des dividendes, à leur date de paiement. Même
        contrat que handle_syncfx. NE FILTRE JAMAIS sur `archived`, comme handle_syncfx_lots : après un
        changement de devise, un dividende d'une position archivée sortirait du total définitivement.
        En cas d'échec, le taux et sa source sont conservés."""
        data = load_data()
        options_cur = data.get("settings", {}).get("currency", "eur")
        fx_ok   = []
        fx_fail = []

        for div in data.get("ctoDivs", []):
            div_id = div.get("id", "?")
            native = div.get("currency")
            date = div.get("date")
            if not date:
                continue
            if not native:
                fx_fail.append({"id": div_id, "error": "devise non définie"})
                continue
            r = fetch_fx_rate_at(native, options_cur, date)
            if r["ok"]:
                div["fxRate"]       = r["rate"]
                div["fxRateSource"] = r["source"]
                fx_ok.append({"id": div_id, "rate": r["rate"], "source": r["source"]})
                print(f"  syncfx dividends [{div_id}]: "
                      f"{native}→{options_cur} @ {date} = {r['rate']} ({r['source']})")
            else:
                fx_fail.append({"id": div_id, "error": r["error"]})
                print(f"  syncfx dividends [{div_id}] ✗: {r['error']}")

        save_data(data)
        self.send_json({"fx_ok": fx_ok, "fx_fail": fx_fail, "data": data})

    def handle_syncfx_historique(self):
        """Sync des taux FX Frankfurter au 31/12 pour chaque ligne historique (⚪ et 🔴 uniquement)."""
        data = load_data()
        options_cur = data.get("settings", {}).get("currency", "eur")
        historique = data.get("historique", [])
        current_year = datetime.now().year
        fx_ok = 0
        fx_fail = 0

        for h in historique:
            year = h.get("year")
            if not year:
                continue
            source = h.get("fxRateSource")
            if source in ("frankfurter", "auto"):
                continue
            from_cur = (h.get("currency") or "eur").upper()
            to_cur   = options_cur.upper()
            if from_cur == to_cur:
                h["fxRate"]       = 1.0
                h["fxRateSource"] = "auto"
                fx_ok += 1
                continue
            if year < 1999:
                h["fxRateSource"] = "ko"
                fx_fail += 1
                continue
            if year >= current_year:
                date_str = datetime.now().strftime("%Y-%m-%d")
                r = fetch_fx_rate_at(from_cur, to_cur, date_str)
                if r["ok"]:
                    h["fxRate"]       = r["rate"]
                    h["fxRateSource"] = "today"
                    fx_ok += 1
                    print(f"  syncfx historique [{year}]: {from_cur}→{to_cur} today = {r['rate']}")
                else:
                    h["fxRateSource"] = "ko"
                    fx_fail += 1
                    print(f"  syncfx historique [{year}] ✗: {r['error']}")
            else:
                date_str = f"{year}-12-31"
                r = fetch_fx_rate_at(from_cur, to_cur, date_str)
                if r["ok"]:
                    h["fxRate"]       = r["rate"]
                    h["fxRateSource"] = "frankfurter"
                    fx_ok += 1
                    print(f"  syncfx historique [{year}]: {from_cur}→{to_cur} @ {date_str} = {r['rate']}")
                else:
                    h["fxRateSource"] = "ko"
                    fx_fail += 1
                    print(f"  syncfx historique [{year}] ✗: {r['error']}")

        save_data(data)
        self.send_json({"fx_ok": fx_ok, "fx_fail": fx_fail, "data": data})

    def handle_export(self):
        zip_name = f"export_{datetime.now().strftime('%Y%m%d')}.zip"
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, content in export_files(load_data()).items():
                zf.writestr(name, content)

        body = zip_buffer.getvalue()
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", f'attachment; filename="{zip_name}"')
        self.send_header("Content-Length", len(body))
        self.end_headers()
        self.wfile.write(body)

    def handle_quit(self):
        self.send_json({"ok": True})
        threading.Timer(0.3, server.shutdown).start()

if __name__ == "__main__":
    print("╔══════════════════════════════════════════════════╗")
    print("║  Portfolio Tracker — running locally             ║")
    print("║  → http://localhost:8080                         ║")
    print("║  → Data file : portfolio_data.json               ║")
    print("║  For stock prices :                              ║")
    print("║    pip install yfinance --break-system-packages  ║")
    print("║  Ctrl+C to quit                                  ║")
    print("╚══════════════════════════════════════════════════╝")
    threading.Timer(1.0, lambda: webbrowser.open(f"http://localhost:{PORT}")).start()
    try:
        server = http.server.HTTPServer(("127.0.0.1", PORT), Handler)
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n👋 Stopped.")
        server.server_close()
