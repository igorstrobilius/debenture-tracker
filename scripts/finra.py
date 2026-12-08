"""Preços de bonds pelo FINRA (TRACE), via a API oficial (api.finra.org).

Precisa de uma credencial gratuita do FINRA API Console nas variáveis de ambiente
FINRA_API_KEY e FINRA_API_SECRET (no GitHub: Settings > Secrets and variables > Actions).
Sem credencial, refresh() não faz nada e os bonds ficam com o preço e a data da última atualização.

Preço de cada bond = último negócio institucional (lote >= US$ 100 mil) dos últimos 30 dias;
se não houver, o último negócio de qualquer tamanho, marcado como lote pequeno.
"""
import base64, datetime as dt, json, os, re, time, urllib.request

TOKEN_URL = "https://ews.fip.finra.org/fip/rest/ews/oauth2/access_token?grant_type=client_credentials"
DATA_URL = "https://api.finra.org/data/group/fixedIncomeMarket/name/corporateAndAgencyTradeHistory"
MIN_LOT = 100_000
JANELA_DIAS = 30
FIELDS = ["tradeExecutionDate", "tradeExecutionTime", "reportedTradeVolume", "lastSalePrice",
          "tradeStatus", "issueSymbolIdentifier", "cusip"]


def _token():
    key, secret = os.environ.get("FINRA_API_KEY"), os.environ.get("FINRA_API_SECRET")
    if not key or not secret:
        return None
    auth = base64.b64encode(f"{key}:{secret}".encode()).decode()
    req = urllib.request.Request(TOKEN_URL, data=b"", method="POST",
                                 headers={"Authorization": f"Basic {auth}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)["access_token"]


def _query(token, field, value, start, end):
    body = {
        "fields": FIELDS,
        "compareFilters": [{"compareType": "EQUAL", "fieldName": field, "fieldValue": value}],
        "dateRangeFilters": [{"fieldName": "tradeExecutionDate", "startDate": start, "endDate": end}],
        "limit": 1000,
    }
    req = urllib.request.Request(DATA_URL, data=json.dumps(body).encode(), method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json"})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                txt = r.read().decode() or "[]"
                return json.loads(txt)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise
            time.sleep(2 * (i + 1))
        except Exception:  # noqa
            time.sleep(2 * (i + 1))
    return None


def _ident(sym):
    """(campo, valor) para consultar o FINRA a partir do símbolo da linha."""
    venue, code = sym.split(":", 1)
    if venue == "FINRA":
        return "issueSymbolIdentifier", code
    # ISIN americano (US/USL/USG...) -> CUSIP = caracteres 3 a 11
    if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d?", code) and code[:2] == "US":
        return "cusip", code[2:11]
    return None


def _pick(trades):
    ok = [t for t in trades if t.get("lastSalePrice") and (t.get("tradeStatus") or "T") not in ("X", "C")]
    if not ok:
        return None
    ok.sort(key=lambda t: (t["tradeExecutionDate"], t.get("tradeExecutionTime") or ""))
    inst = [t for t in ok if (t.get("reportedTradeVolume") or 0) >= MIN_LOT]
    t = inst[-1] if inst else ok[-1]
    d = t["tradeExecutionDate"]
    vol = sum(x.get("reportedTradeVolume") or 0 for x in ok if x["tradeExecutionDate"] == d)
    return {"px": round(float(t["lastSalePrice"]), 3), "pxd": d, "lote": "inst" if inst else "peq", "vold": round(vol)}


def refresh(rows, log=print):
    """Atualiza px/pxd/lote das linhas com preço do TRACE. Devolve quantas linhas atualizou (None sem credencial)."""
    try:
        token = _token()
    except Exception as e:  # noqa
        log(f"  FINRA: falha na autenticação ({e})")
        return None
    if not token:
        log("  FINRA: sem FINRA_API_KEY/FINRA_API_SECRET; bonds ficam com o último preço salvo")
        return None
    end = dt.date.today()
    start = (end - dt.timedelta(days=JANELA_DIAS)).isoformat()
    n = 0
    for r in rows:
        idt = _ident(r.get("sym") or "")
        if not idt:
            continue
        try:
            trades = _query(token, *idt, start, end.isoformat())
        except urllib.error.HTTPError as e:
            log(f"  FINRA: acesso negado ao histórico de negócios (HTTP {e.code}); verifique se a credencial tem acesso")
            return n
        p = _pick(trades or [])
        if p:
            r.update(p)
            r["fonte_px"] = "FINRA"
            n += 1
        time.sleep(0.2)
    log(f"  FINRA: {n} de {len(rows)} bonds com preço do TRACE")
    return n
