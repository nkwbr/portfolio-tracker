"""Outils communs aux tests. Aucun accès réseau, aucun accès à portfolio_data.json."""
import copy
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import portfolio_tracker as app  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="portfolio-tests-")
app.DATA_FILE = Path(_TMP.name) / "portfolio_data.json"


def _no_network(*args, **kwargs):
    raise AssertionError("network call during tests")


app.urllib.request.urlopen = _no_network
app.fetch_fx_rate_at = _no_network

FX = {"eurusd": 1.1, "eurchf": 0.95, "usdchf": 0.86, "eurgbp": 0.85,
      "eurjpy": 160.0, "eurhkd": 8.6, "eurcny": 7.8}


def run_js(data, code, **options):
    """Exécute `code` dans la portée d'app.js, `data` tenant lieu de portefeuille chargé."""
    node = shutil.which("node")
    if not node:
        raise AssertionError("Node.js is required to run these tests (not to run the application).")
    request = json.dumps({"data": data, "code": code, **options})
    done = subprocess.run([node, str(ROOT / "tests" / "harness.js")], input=request,
                          capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


def portfolio(**keys):
    data = copy.deepcopy(app.DEFAULT_DATA)
    data["settings"]["currency"] = "eur"
    data["fxRates"] = dict(FX)
    data.update(keys)
    return data


def position(purchases=(), **keys):
    return {"id": 1, "name": "Test", "ticker": "test:eur", "currency": "eur", "livePrice": 2500,
            "priceSource": "manual", "priceDate": "2026-01-01 00:00:00",
            "purchases": list(purchases), **keys}


def lot(date, qty, price, fees=0, rate=1, source="ok", **keys):
    return {"date": date, "qty": qty, "price": price, "fees": fees,
            "fxRate": rate, "fxRateSource": source, **keys}


def reward(date, qty):
    """Récompense de staking, taux jamais synchronisé."""
    return lot(date, qty, 0, rate=None, source=None, kind="staking")


def sale(id_, date, qty, price=2500, **keys):
    return {"id": id_, "posId": 1, "sellDate": date, "qSold": qty, "priceSell": price, "feesSell": 0,
            "name": "Test", "currency": "eur", "fxRateSell": 1, "fxRateSellSource": "auto", **keys}


def dividend(id_, date, amount, currency="usd", rate=None, source=None, pos_id=1):
    return {"id": id_, "posId": pos_id, "date": date, "amount": amount, "currency": currency,
            "fxRate": rate, "fxRateSource": source}
