"""
Signaux XAUUSD -> Telegram (aucune dépendance externe, Python 3 standard).
Stratégie : MA200 M15/H1, structure sommets/creux, zone Fibonacci 56-74, RSI + bougies.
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
MIN_SWING = 20.0        # élan minimum pour mesurer le Fibonacci (points)
FIB_LO, FIB_HI = 0.56, 0.74
FLIP_AGAINST_H1 = 21.0  # cassure de la MA200 M15 CONTRE la tendance H1
FLIP_WITH_H1 = 11.0     # cassure de la MA200 M15 DANS le sens de la H1
SWING_MIN = 10.0        # taille minimale d'un « mouvement » (sommet ou creux), en points
BARS_AFTER_LOW = 8      # le signal doit venir dans les 8 bougies (2 h) après le creux du repli
CROSS_WINDOW = 3        # le croisement RSI doit dater de 3 bougies max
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
    """Rejoue l'historique : tendance M15 (1 haussier, -1 baissier) avec cassures validées.
    Retourne aussi `start` : index de la bougie où le marché actuel a commencé
    (cassure validée), ou None si aucune cassure dans l'historique."""
    state, j, h, start = None, -1, None, None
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
        if (state == 1 and d < -thr) or (state == -1 and d > thr):
            state, start = new, i
    return state, h, start


def mirror(bars):
    """Miroir des prix : on code uniquement la logique BUY (SELL = miroir)."""
    return [{"t": b["t"], "o": -b["o"], "h": -b["l"], "l": -b["h"], "c": -b["c"]}
            for b in bars]


def zigzag(bars, sw=SWING_MIN):
    """Détecte les sommets (H) et creux (L) des mouvements d'au moins `sw` points.
    Liste [index, prix, 'H'/'L'] ; le dernier point est provisoire (extrême en cours)."""
    pts, direction, hi, lo = [], 0, 0, 0
    for i, b in enumerate(bars):
        if direction == 0:
            if b["h"] > bars[hi]["h"]:
                hi = i
            if b["l"] < bars[lo]["l"]:
                lo = i
            if bars[hi]["h"] - bars[lo]["l"] >= sw:
                if hi > lo:
                    pts = [[lo, bars[lo]["l"], "L"], [hi, bars[hi]["h"], "H"]]
                    direction = 1
                else:
                    pts = [[hi, bars[hi]["h"], "H"], [lo, bars[lo]["l"], "L"]]
                    direction = -1
        elif direction == 1:
            if b["h"] > pts[-1][1]:
                pts[-1] = [i, b["h"], "H"]
            elif pts[-1][1] - b["l"] >= sw:
                pts.append([i, b["l"], "L"])
                direction = -1
        else:
            if b["l"] < pts[-1][1]:
                pts[-1] = [i, b["l"], "L"]
            elif b["h"] - pts[-1][1] >= sw:
                pts.append([i, b["h"], "H"])
                direction = 1
    return pts


def setup(bars, start):
    """Structure + 1ère confirmation (version BUY). Retourne (infos, None) ou (None, raison).
    Mouvement k = (sommet H_k, creux L_k du repli qui suit). Le repli en cours est comparé
    au mouvement précédent (H_k-1, L_k-1) : il faut H_k > H_k-1 ET L_k > L_k-1.
    Le Fibonacci se mesure sur l'élan L_k-1 -> H_k (au moins 20 points)."""
    pts = zigzag(bars)
    t = len(bars) - 1
    core = pts if pts and pts[-1][2] == "L" else pts[:-1]
    if len(core) < 3:
        return None, "Pas assez de mouvements détectés."
    Lk, Hk, Lp = core[-1], core[-2], core[-3]
    Hp = core[-4] if len(core) >= 4 else None
    if pts[-1][2] == "H" and pts[-1][1] > Hk[1]:
        return None, "Le prix a déjà dépassé le sommet : plus de repli à jouer."
    if t - Lk[0] > BARS_AFTER_LOW:
        return None, "Le creux du repli est trop ancien."
    R = Hk[1] - Lp[1]
    if R < MIN_SWING:
        return None, "Élan de %.1f points : moins de %.0f." % (R, MIN_SWING)
    if Lk[1] <= Lp[1]:
        return None, "Le creux du repli (%.2f) est sous le départ de l'élan (%.2f)." % (Lk[1], Lp[1])
    lo, hi = Hk[1] - FIB_HI * R, Hk[1] - FIB_LO * R
    if Lk[1] > hi:
        return None, "Le repli n'a pas atteint la zone Fibonacci 56-74 %."
    # Logique sommets / creux de plus en plus hauts
    dans_le_marche = Hp is not None and (start is None or Hp[0] >= start)
    if dans_le_marche:
        if not (Hk[1] > Hp[1] and Lk[1] > Lp[1]):
            return None, ("Mouvement invalide : sommet %.2f (précédent %.2f), creux %.2f "
                          "(précédent %.2f)." % (Hk[1], Hp[1], Lk[1], Lp[1]))
    elif start is None:
        return None, "Historique insuffisant pour juger la structure."
    # sinon : 1er mouvement du nouveau marché après cassure validée -> autorisé
    return {"H": Hk[1], "L": Lk[1], "Lp": Lp[1], "R": R, "lo": lo, "hi": hi}, None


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

    m15 = closed_only(fetch("15min", 2500), timedelta(minutes=15))
    h1 = closed_only(fetch("1h", 1000), timedelta(hours=1))
    last = m15[-1]
    if datetime.now(timezone.utc) - (last["t"] + timedelta(minutes=15)) > timedelta(minutes=40):
        print("Marché fermé / données anciennes, rien à faire.")
        return

    closes = [b["c"] for b in m15]
    ma15 = sma(closes, MA_LEN)
    state, h1dir, start = replay_trend(m15, ma15, h1, trend_h1(h1))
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

    bars = m15 if state == 1 else mirror(m15)
    fib, why = setup(bars, start)
    if not fib:
        print(why)
        return
    pat = pattern(bars)
    if not pat:
        print("Structure et Fibonacci validés, mais pas de figure de confirmation.")
        return

    r = rsi(closes, RSI_LEN)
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
    emoji = "🟢" if side == "BUY" else "🔴"
    msg = ("%s SIGNAL %s XAUUSD\n"
           "Prix : %.2f (clôture M15 %s UTC)\n"
           "MA200 M15 : %.2f | H1 : %s\n"
           "Mouvement : sommet %.2f, creux %.2f (élan %.1f pts depuis %.2f)\n"
           "Zone Fibo 56-74 : %.2f - %.2f\n"
           "Confirmation %s : %s\n"
           "RSI : %.1f / sa moyenne %.1f") % (
        emoji, side, price, last["t"].strftime("%d/%m %H:%M"), ma,
        {1: "haussier", -1: "baissier", None: "?"}[h1dir],
        state * fib["H"], state * fib["L"], fib["R"], state * fib["Lp"],
        z[0], z[1], kind, pat, r[-1], rm[-1])
    telegram(msg)
    st[side] = last["t"].isoformat()
    with open(STATE_FILE, "w") as f:
        json.dump(st, f)
    print("Signal envoyé :", side)


if __name__ == "__main__":
    main()
        
