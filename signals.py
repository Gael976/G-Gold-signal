"""
Signaux XAUUSD -> Telegram (aucune dépendance externe, Python 3 standard).
Stratégie : MA200 M15/H1, zone Fibonacci 56-74, RSI + bougies de confirmation.
1 point = 1,00 $ sur l'or.
"""
import os, json, urllib.request, urllib.parse
from datetime import datetime, timedelta, timezone

# ============ RÉGLAGES (modifiables) ============
SYMBOL = "XAU/USD"
MA_LEN = 200            # moyenne mobile simple
RSI_LEN = 14
RSI_MA_LEN = 14         # moyenne mobile (SMA) du RSI
DOJI_RATIO = 0.45       # doji : corps <= 45 % de la bougie
MIN_SWING = 20.0        # mouvement minimum pour le Fibonacci (points)
FIB_LO, FIB_HI = 0.56, 0.74
FLIP_AGAINST_H1 = 21.0  # cassure de la MA200 M15 CONTRE la tendance H1
FLIP_WITH_H1 = 11.0     # cassure de la MA200 M15 DANS le sens de la H1
CROSS_WINDOW = 3        # le croisement RSI doit dater de 3 bougies max
PIVOT = 3               # force des points hauts/bas (bougies de chaque côté)
COOLDOWN_BARS = 4       # pas 2 signaux de même sens à moins de 4 bougies M15
STATE_FILE = "last_signal.json"
# ================================================


def fetch(interval, size):
    q = urllib.parse.urlencode({
        "symbol": SYMBOL, "interval": interval, "outputsize": size,
        "timezone": "UTC", "apikey": os.environ["TD_KEY"]})
    req = urllib.request.Request(
        "https://api.twelvedata.com/time_series?" + q,
        headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    if "values" not in data:
        raise RuntimeError("Erreur données : %s" % data)
    bars = []
    for v in data["values"]:
        t = datetime.strptime(v["datetime"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        bars.append({"t": t, "o": float(v["open"]), "h": float(v["high"]),
                     "l": float(v["low"]), "c": float(v["close"])})
    bars.sort(key=lambda b: b["t"])
    return bars


def closed_only(bars, delta):
    now = datetime.now(timezone.utc)
    return [b for b in bars if b["t"] + delta <= now]


def sma(vals, n):
    out = [None] * len(vals)
    for i in range(n - 1, len(vals)):
        w = vals[i - n + 1:i + 1]
        if None not in w:
            out[i] = sum(w) / n
    return out


def rsi(closes, n):
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    gains = [max(closes[i] - closes[i - 1], 0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0) for i in range(1, len(closes))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(closes)):
        ag = (ag * (n - 1) + gains[i - 1]) / n
        al = (al * (n - 1) + losses[i - 1]) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def trend_h1(h1):
    closes = [b["c"] for b in h1]
    ma = sma(closes, MA_LEN)
    return [None if ma[i] is None else (1 if closes[i] > ma[i] else -1)
            for i in range(len(h1))]


def replay_trend(m15, ma15, h1, h1tr):
    """Rejoue l'historique pour retrouver l'état de tendance (1 haussier, -1 baissier)."""
    state, j, h = None, -1, None
    for i, b in enumerate(m15):
        if ma15[i] is None:
            continue
        close_time = b["t"] + timedelta(minutes=15)
        while j + 1 < len(h1) and h1[j + 1]["t"] + timedelta(hours=1) <= close_time:
            j += 1
        h = h1tr[j] if j >= 0 else None
        d = b["c"] - ma15[i]
        if state is None:
            state = 1 if d > 0 else -1
            continue
        new = -state
        thr = FLIP_AGAINST_H1 if (h is None or new != h) else FLIP_WITH_H1
        if state == 1 and d < -thr:
            state = -1
        elif state == -1 and d > thr:
            state = 1
    return state, h


def mirror(bars):
    """Miroir des prix : permet de coder uniquement la logique BUY (SELL = miroir)."""
    return [{"t": b["t"], "o": -b["o"], "h": -b["l"], "l": -b["h"], "c": -b["c"]}
            for b in bars]


def pivots_low(bars):
    idx = []
    for i in range(PIVOT, len(bars) - PIVOT):
        l = bars[i]["l"]
        if all(l < bars[i - j]["l"] and l <= bars[i + j]["l"] for j in range(1, PIVOT + 1)):
            idx.append(i)
    return idx


def high_lock(bars):
    """Règle des sommets (version BUY) : si le dernier sommet est plus bas que le
    précédent, on bloque les signaux jusqu'à ce qu'un prix dépasse le sommet précédent.
    Retourne le niveau à dépasser, ou None si rien n'est bloqué."""
    last_pivot, lock = None, None
    for t in range(len(bars)):
        i = t - PIVOT
        if i >= PIVOT:
            h = bars[i]["h"]
            if all(h > bars[i - j]["h"] and h >= bars[i + j]["h"] for j in range(1, PIVOT + 1)):
                if last_pivot is not None and h < last_pivot and lock is None:
                    lock = last_pivot
                last_pivot = h
        if lock is not None and bars[t]["h"] > lock:
            lock = None
    return lock


def find_fib(bars):
    """1ère confirmation : le prix est entré dans la zone 56-74 d'un mouvement >= 20 pts."""
    t = len(bars) - 1
    for il in reversed(pivots_low(bars)[-6:]):
        L = bars[il]["l"]
        seg = bars[il:]
        if min(b["l"] for b in seg) < L:
            continue
        k = max(range(len(seg)), key=lambda x: seg[x]["h"])
        H, ih = seg[k]["h"], il + k
        R = H - L
        if R < MIN_SWING:
            continue
        lo, hi = H - FIB_HI * R, H - FIB_LO * R
        touched = [i for i in range(ih + 1, t + 1)
                   if bars[i]["l"] <= hi and bars[i]["h"] >= lo]
        if touched:
            return {"L": L, "H": H, "R": R, "lo": lo, "hi": hi}
    return None


def pattern(bars):
    """Doji + bougie de confirmation, avalement, ou 2 bougies de confirmation (version BUY)."""
    a, b, c = bars[-3], bars[-2], bars[-1]
    body = lambda x: x["c"] - x["o"]

    def doji(x):
        r = x["h"] - x["l"]
        return r > 0 and abs(body(x)) <= DOJI_RATIO * r

    if body(c) <= 0:
        return None
    if doji(b):
        return "doji + bougie de confirmation"
    if body(b) < 0 and c["c"] >= b["o"] and c["o"] <= b["c"]:
        return "avalement"
    if body(b) > 0 and body(a) < 0 and body(b) + body(c) > -body(a):
        return "2 bougies de confirmation"
    return None


def telegram(text):
    url = "https://api.telegram.org/bot%s/sendMessage" % os.environ["TG_TOKEN"]
    data = urllib.parse.urlencode({"chat_id": os.environ["TG_CHAT"], "text": text}).encode()
    urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30)


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def main():
    if os.getenv("TEST", "").lower() in ("1", "true"):
        telegram("✅ Test : le bot de signaux XAUUSD fonctionne.")
        print("Message de test envoyé.")
        return

    m15 = closed_only(fetch("15min", 1200), timedelta(minutes=15))
    h1 = closed_only(fetch("1h", 600), timedelta(hours=1))
    last = m15[-1]
    if datetime.now(timezone.utc) - (last["t"] + timedelta(minutes=15)) > timedelta(minutes=40):
        print("Marché fermé / données anciennes, rien à faire.")
        return

    closes = [b["c"] for b in m15]
    ma15 = sma(closes, MA_LEN)
    state, h1dir = replay_trend(m15, ma15, h1, trend_h1(h1))
    if state is None or ma15[-1] is None:
        print("Pas assez d'historique.")
        return

    ma = ma15[-1]
    price = last["c"]
    side = "BUY" if state == 1 else "SELL"
    print("%s | prix %.2f | MA200 %.2f | tendance M15 %s | H1 %s" % (
        last["t"], price, ma, side, {1: "haussier", -1: "baissier", None: "?"}[h1dir]))

    # Règle 2 : BUY seulement au-dessus de la MA200, SELL seulement en dessous
    if state * (price - ma) <= 0:
        print("Prix du mauvais côté de la MA200 : pas de signal.")
        return

    full = m15 if state == 1 else mirror(m15)
    lock = high_lock(full[-600:])
    if lock is not None:
        print("Sommet plus bas que le précédent : attente d'un dépassement de %.2f." % (state * lock))
        return

    bars = full[-250:]
    fib = find_fib(bars)
    if not fib:
        print("Pas de zone Fibonacci 56-74 validée.")
        return
    pat = pattern(bars)
    if not pat:
        print("Pas de figure de confirmation sur la dernière bougie.")
        return

    r, rm = rsi(closes, RSI_LEN), None
    rm = sma(r, RSI_MA_LEN)
    if r[-1] is None or rm[-1] is None:
        return
    rel = lambda k: state * (r[k] - rm[k])
    if rel(-1) <= 0:
        print("RSI pas dans le sens de la tendance.")
        return
    cross = any(rel(-k) > 0 and rel(-k - 1) <= 0 for k in range(1, CROSS_WINDOW + 1))
    kind = "A : croisement RSI / sa moyenne" if cross else "B : RSI aligné"

    # Anti-doublon
    st = load_state()
    prev = st.get(side)
    if prev:
        prev_t = datetime.fromisoformat(prev)
        if last["t"] - prev_t < timedelta(minutes=15 * COOLDOWN_BARS):
            print("Signal déjà envoyé récemment.")
            return

    z = sorted([state * fib["lo"], state * fib["hi"]])
    swing = sorted([state * fib["L"], state * fib["H"]])
    emoji = "🟢" if side == "BUY" else "🔴"
    msg = ("%s SIGNAL %s XAUUSD\n"
           "Prix : %.2f (clôture M15 %s UTC)\n"
           "MA200 M15 : %.2f | H1 : %s\n"
           "Zone Fibo 56-74 : %.2f - %.2f (mouvement %.1f pts)\n"
           "Confirmation %s : %s\n"
           "RSI : %.1f / sa moyenne %.1f") % (
        emoji, side, price, last["t"].strftime("%d/%m %H:%M"), ma,
        {1: "haussier", -1: "baissier", None: "?"}[h1dir],
        z[0], z[1], fib["R"], kind, pat, r[-1], rm[-1])
    telegram(msg)
    st[side] = last["t"].isoformat()
    with open(STATE_FILE, "w") as f:
        json.dump(st, f)
    print("Signal envoyé :", side)


if __name__ == "__main__":
    main()
