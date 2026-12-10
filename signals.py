"""
Signaux XAUUSD -> Telegram (aucune dépendance externe, Python 3 standard).
Stratégie : MA200 M15/H1, structure sommets/creux, zone Fibonacci 56-74,
RSI + bougies de confirmation, gestion de l'imbalance.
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
FLIP_AGAINST_H1 = 21.0  # cassure de la MA200 M15 CONTRE la tendance H1 (mèche comprise)
FLIP_WITH_H1 = 11.0     # cassure de la MA200 M15 DANS le sens de la H1 (mèche comprise)
RETRACE_SPLIT = 0.40    # un repli qui entre dans la zone 40-50 % (donc dès 40 %) du mouvement le termine
MAX_MOVE = 50.0         # aucun mouvement ne dépasse 50 points : au-delà, il est coupé en deux mouvements
CHART_OFFSET_H = 2      # heure de votre graphique (GMT+2) pour l'affichage dans le journal
CROSS_WINDOW = 3        # le croisement RSI doit dater de 3 bougies max
IMBALANCE_MIN = 4.0     # au-delà : on attend que le vide soit comblé avant le signal
FILL_RATIO = 0.5        # il suffit que la mèche comble la moitié du vide
CONTINUE_PTS = 15.0     # si le mouvement continue de 15 points sans combler : on recommence au Fibonacci
SCAN_BARS = 60          # nombre de bougies M15 relues à chaque lancement
COOLDOWN_BARS = 4       # pas 2 signaux de même sens à moins de 4 bougies M15
STATE_FILE = "last_signal.json"
CALL_LANG = "en-GB-Standard-B"   # voix de l'appel (le texte est en anglais : « BUY GOLD »)
CALL_REPEAT = 2                  # nombre de fois où la voix répète le message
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
    """Rejoue l'historique bougie par bougie.
    Pour chaque bougie : tendance M15 (1 haussier, -1 baissier), tendance H1, et `start`
    = index de la bougie où le marché actuel a commencé (cassure validée), ou None.
    La cassure compte dès que la MÈCHE dépasse 21 points (contre la H1) ou 11 points (avec la H1)
    de la MA200. Si une bougie franchit les deux seuils, on suppose que la mèche opposée à sa
    couleur s'est formée en premier (bas d'une bougie haussière, haut d'une bougie baissière)."""
    n = len(m15)
    states, hdirs, starts = [None] * n, [None] * n, [None] * n
    state, j, start = None, -1, None
    for i, b in enumerate(m15):
        if ma15[i] is None:
            continue
        close_time = b["t"] + timedelta(minutes=15)
        while j + 1 < len(h1) and h1[j + 1]["t"] + timedelta(hours=1) <= close_time:
            j += 1
        h = h1tr[j] if j >= 0 else None
        ma = ma15[i]
        if state is None:
            state = 1 if b["c"] > ma else -1
        else:
            order = ("l", "h") if b["c"] >= b["o"] else ("h", "l")
            for side in order:
                new = -state
                thr = FLIP_AGAINST_H1 if (h is None or new != h) else FLIP_WITH_H1
                if state == 1 and side == "l" and ma - b["l"] >= thr:
                    state, start = -1, i
                elif state == -1 and side == "h" and b["h"] - ma >= thr:
                    state, start = 1, i
        states[i], hdirs[i], starts[i] = state, h, start
    return states, hdirs, starts


def mirror(bars):
    """Miroir des prix : on code uniquement la logique BUY (SELL = miroir)."""
    return [{"t": b["t"], "o": -b["o"], "h": -b["l"], "l": -b["h"], "c": -b["c"]}
            for b in bars]


def zigzag(bars, ratio=RETRACE_SPLIT, cap=MAX_MOVE):
    """Repère les sommets (H) et creux (L) des mouvements, SANS seuil de bougies.
    - Un mouvement va de son point de départ à son extrême en cours.
    - Un repli (mèches comprises) qui atteint `ratio` (40 %) du mouvement le termine : le repli
      devient un nouveau mouvement. En dessous de 40 %, c'est le même mouvement.
    - Aucun mouvement ne dépasse `cap` (50 points). Si le prix continue après la bougie qui
      atteint 50 points (sans repli de 40 %), le mouvement est coupé : le suivant commence à
      l'extrême atteint par cette bougie et se poursuit avec la bougie suivante.
    Juste après une coupure, le recul qui termine le nouveau mouvement se mesure au moins sur
    40 % de 50 points, pour ne pas compter de simples soubresauts.
    Liste [index, prix, 'H'/'L'] ; le dernier point est l'extrême en cours (provisoire)."""
    if not bars:
        return []
    # Départ : premier mouvement repéré sur les 20 premières bougies (seulement pour amorcer)
    n0 = min(len(bars), 20)
    lo_i = min(range(n0), key=lambda k: bars[k]["l"])
    hi_i = max(range(n0), key=lambda k: bars[k]["h"])
    if lo_i < hi_i:
        pts, up, first = [[lo_i, bars[lo_i]["l"], "L"], [hi_i, bars[hi_i]["h"], "H"]], True, hi_i + 1
    elif hi_i < lo_i:
        pts, up, first = [[hi_i, bars[hi_i]["h"], "H"], [lo_i, bars[lo_i]["l"], "L"]], False, lo_i + 1
    else:
        pts, up, first = [[0, bars[0]["l"], "L"], [0, bars[0]["h"], "H"]], True, 1
    capped, cap_i, floor = None, 0, 0.0   # coupure en attente / index de la bougie / taille minimale de référence
    for i in range(first, len(bars)):
        b = bars[i]
        # ordre des mèches dans la bougie : bas d'abord si haussière, haut d'abord si baissière
        ticks = (("l", b["l"]), ("h", b["h"])) if b["c"] >= b["o"] else (("h", b["h"]), ("l", b["l"]))
        for kind, price in ticks:
            start, ext = pts[-2][1], pts[-1][1]
            ref = max(abs(ext - start), floor)
            if up:
                progress = kind == "h" and price > ext
                counter = ext - price if kind == "l" else 0.0
                top, opp = "H", "L"
            else:
                progress = kind == "l" and price < ext
                counter = price - ext if kind == "h" else 0.0
                top, opp = "L", "H"
            if progress:
                if capped is not None:
                    # le mouvement de 50 points est fini ; le suivant démarre à son extrême
                    pts.append([cap_i, ext, opp])
                    pts.append([i, price, top])
                    floor, capped = capped, None
                else:
                    pts[-1] = [i, price, top]
            elif ref > 0 and counter >= ratio * ref:
                pts.append([i, price, opp])
                up = not up
                floor, capped = 0.0, None
            start, ext = pts[-2][1], pts[-1][1]
            if capped is None and abs(ext - start) >= cap:
                capped, cap_i = abs(ext - start), i
    return pts


def zstart_for(ctx, p, state):
    """Index où commence l'analyse des mouvements pour la bougie p.
    - Après une cassure validée : le point de retournement du marché précédent
      (son extrême), pour ne compter que les sommets et creux du nouveau marché.
    - Sans cassure dans l'historique : les 600 dernières bougies."""
    start = ctx["starts"][p]
    if start is None:
        return max(0, p - 600)
    prev = ctx["starts"][start - 1] if start > 0 else None
    lo = max(prev if prev is not None else 0, start - 300)
    ob = ctx["orient"][state]
    return min(range(lo, start + 1), key=lambda k: ob[k]["l"])


def setup(bars, start, cancel=-1, zstart=0):
    """Structure + 1ère confirmation (version BUY). Retourne (infos, None) ou (None, raison).
    Mouvement k = (sommet H_k, creux L_k du repli qui suit). Le repli est comparé au mouvement
    précédent (H_k-1, L_k-1) : il faut H_k > H_k-1 ET L_k > L_k-1.
    Fibonacci : élan L_k-1 -> H_k (20 points minimum) ; il suffit qu'une partie d'une bougie
    (mèche comprise) touche la zone 56-74 %. Le repli ne doit pas passer sous le départ de l'élan.
    `start` : début du marché actuel (cassure validée) ; `cancel` : index d'une annulation."""
    pts = [[i + zstart, pr, ty] for i, pr, ty in zigzag(bars[zstart:])]
    core = pts if pts and pts[-1][2] == "L" else pts[:-1]
    if len(core) < 3:
        return None, "Pas assez de mouvements détectés."
    Lk, Hk, Lp = core[-1], core[-2], core[-3]
    Hp = core[-4] if len(core) >= 4 else None
    if Lk[0] <= cancel:
        return None, "Nouveau repli nécessaire (on recommence au Fibonacci après une annulation)."
    if start is not None and Lk[0] <= start:
        return None, "Le repli appartient à l'ancien marché (avant la cassure validée)."
    R = Hk[1] - Lp[1]
    if R < MIN_SWING:
        return None, "Élan de %.1f points : moins de %.0f." % (R, MIN_SWING)
    if Lk[1] <= Lp[1]:
        return None, "Le creux du repli (%.2f) est sous le départ de l'élan (%.2f)." % (Lk[1], Lp[1])
    lo, hi = Hk[1] - FIB_HI * R, Hk[1] - FIB_LO * R
    if Lk[1] > hi:
        return None, "Le repli n'a pas atteint la zone Fibonacci 56-74 %."
    dans_le_marche = Hp is not None and (start is None or Hp[0] >= start)
    if dans_le_marche:
        if not (Hk[1] > Hp[1] and Lk[1] > Lp[1]):
            return None, ("Mouvement invalide : sommet %.2f (précédent %.2f), creux %.2f "
                          "(précédent %.2f)." % (Hk[1], Hp[1], Lk[1], Lp[1]))
    elif start is None:
        return None, "Historique insuffisant pour juger la structure."
    return {"H": Hk[1], "L": Lk[1], "Lp": Lp[1], "R": R, "lo": lo, "hi": hi}, None


def pattern(bars):
    """2ème confirmation (version BUY) : doji + bougie de confirmation, avalement, ou
    2 bougies de confirmation. Retourne (nom, imbalance) ou None.
    Imbalance = vide entre les mèches des deux bougies concernées : bas de la bougie de
    confirmation moins haut de la bougie précédente (0 s'il n'y a pas de vide)."""
    a, b, c = bars[-3], bars[-2], bars[-1]
    body = lambda x: x["c"] - x["o"]

    def doji(x):
        r = x["h"] - x["l"]
        return r > 0 and abs(body(x)) <= DOJI_RATIO * r

    if body(c) <= 0:
        return None
    imb = max(0.0, c["l"] - b["h"])
    if doji(b):
        return "doji + bougie de confirmation", imb
    if body(b) < 0 and c["c"] >= b["o"] and c["o"] <= b["c"]:
        return "avalement", imb
    if body(b) > 0 and body(a) < 0 and body(b) + body(c) > -body(a):
        return "2 bougies de confirmation", imb
    return None


def evaluate(ctx, p, cancel, verbose=False):
    """Toutes les conditions à la bougie p. Retourne (infos, None) ou (None, raison)."""
    st, ma = ctx["states"][p], ctx["ma"][p]
    if st is None or ma is None:
        return None, "Pas assez d'historique."
    if st * (ctx["closes"][p] - ma) <= 0:
        return None, "Prix du mauvais côté de la MA200 : pas de signal."
    ob = ctx["orient"][st][:p + 1]
    zs = zstart_for(ctx, p, st)
    fib = None
    if verbose:
        fib, why = setup(ob, ctx["starts"][p], cancel, zs)
        if not fib:
            return None, why
    pat = pattern(ob) if p >= 2 else None
    if not pat:
        return None, "Structure et Fibonacci validés, mais pas de figure de confirmation." if verbose \
            else "Pas de figure de confirmation."
    name, imb = pat
    r, rm = ctx["rsi"], ctx["rsima"]
    rel = lambda k: st * (r[k] - rm[k]) if (r[k] is not None and rm[k] is not None) else 0
    if rel(p) <= 0:
        return None, "RSI pas dans le sens de la tendance."
    cross = any(rel(p - k) > 0 and rel(p - k - 1) <= 0 for k in range(CROSS_WINDOW))
    kind = "A : croisement RSI / sa moyenne" if cross else "B : RSI aligné"
    if fib is None:
        fib, why = setup(ob, ctx["starts"][p], cancel, zs)
        if not fib:
            return None, why
    return {"state": st, "pattern": name, "imb": imb, "kind": kind, "fib": fib, "p": p,
            "top": ob[p]["l"], "bottom": ob[p - 1]["h"], "filled": False}, None


def scan(ctx, t):
    """Relit les dernières bougies dans l'ordre. Retourne (signal ou None, note).
    - imbalance <= 4 points : signal dès la figure de confirmation.
    - imbalance > 4 points : on attend qu'une mèche comble au moins la moitié du vide ;
      si le prix continue de 15 points sans combler, on annule et on recommence au Fibonacci."""
    pending, cancel, found, note = None, -1, None, ""
    for p in range(max(2, t - SCAN_BARS), t + 1):
        st = ctx["states"][p]
        if pending is not None:
            if st != pending["state"]:
                pending, cancel = None, p
                continue
            b = ctx["orient"][st][p]
            top, bottom = pending["top"], pending["bottom"]
            fills = b["l"] <= top - FILL_RATIO * (top - bottom)
            goes = b["h"] >= top + CONTINUE_PTS
            if not fills and not goes:
                if p == t:
                    note = "Imbalance de %.1f pts en attente de remplissage (vide %.2f - %.2f)." % (
                        pending["imb"], st * bottom, st * top)
                continue
            if fills and (not goes or b["c"] > b["o"]):
                # On garde le repli et le Fibonacci validés à la figure de confirmation :
                # il faut seulement que la tendance tienne, que le prix reste du bon côté de
                # la MA200 et que la mèche ne passe pas sous le départ de l'élan.
                ma = ctx["ma"][p]
                ok = (ma is not None and st * (ctx["closes"][p] - ma) > 0
                      and b["l"] > pending["fib"]["Lp"])
                if ok:
                    ev = dict(pending)
                    ev.update({"filled": True, "p": p})
                    if p == t:
                        found = ev
                else:
                    cancel = p
                    if p == t:
                        note = "Vide comblé mais le setup n'est plus valide : on recommence au Fibonacci."
                pending = None
            else:
                pending, cancel = None, p
                if p == t:
                    note = "Le mouvement a continué de %.0f points sans combler le vide : on recommence au Fibonacci." % CONTINUE_PTS
            continue
        ev, why = evaluate(ctx, p, cancel, verbose=(p == t))
        if ev is None:
            if p == t:
                note = why
            continue
        if ev["imb"] > IMBALANCE_MIN:
            pending = ev
            if p == t:
                note = "Imbalance de %.1f pts : on attend qu'une mèche comble la moitié du vide." % ev["imb"]
        elif p == t:
            found = ev
    return found, note


def telegram(text):
    url = "https://api.telegram.org/bot%s/sendMessage" % os.environ["TG_TOKEN"]
    data = urllib.parse.urlencode({"chat_id": os.environ["TG_CHAT"], "text": text}).encode()
    urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30)


def callmebot(text):
    """Appel vocal Telegram gratuit via CallMeBot (si le secret TG_USER est défini)."""
    user = os.environ.get("TG_USER", "").strip()
    if not user:
        print("Appel non configuré (secret TG_USER absent).")
        return
    q = urllib.parse.urlencode({"user": user, "text": text, "lang": CALL_LANG,
                                "rpt": CALL_REPEAT, "cc": "no"})
    try:
        req = urllib.request.Request("https://api.callmebot.com/start.php?" + q,
                                     headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            print("Appel CallMeBot demandé (réponse %s)." % r.status)
    except Exception as e:
        print("Appel CallMeBot impossible :", e)


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def main():
    if os.getenv("TEST", "").lower() in ("1", "true"):
        telegram("TEST GOLD")
        callmebot("TEST GOLD")
        print("Message de test envoyé.")
        return

    m15 = closed_only(fetch("15min", 2500), timedelta(minutes=15))
    h1 = closed_only(fetch("1h", 1000), timedelta(hours=1))
    t = len(m15) - 1
    last = m15[t]
    if datetime.now(timezone.utc) - (last["t"] + timedelta(minutes=15)) > timedelta(minutes=40):
        print("Marché fermé / données anciennes, rien à faire.")
        return

    closes = [b["c"] for b in m15]
    ma15 = sma(closes, MA_LEN)
    states, hdirs, starts = replay_trend(m15, ma15, h1, trend_h1(h1))
    state = states[t]
    if state is None or ma15[t] is None:
        print("Pas assez d'historique.")
        return
    r = rsi(closes, RSI_LEN)
    rm = sma(r, RSI_MA_LEN)
    ctx = {"closes": closes, "ma": ma15, "rsi": r, "rsima": rm, "states": states,
           "starts": starts, "orient": {1: m15, -1: mirror(m15)}}

    ma, price = ma15[t], last["c"]
    side = "BUY" if state == 1 else "SELL"
    h1dir = hdirs[t]
    h1txt = {1: "haussier", -1: "baissier", None: "?"}[h1dir]
    print("%s | prix %.2f | MA200 %.2f | tendance M15 %s | H1 %s" % (
        last["t"], price, ma, side, h1txt))

    zs = zstart_for(ctx, t, state)
    pts = [[i + zs, pr, ty] for i, pr, ty in zigzag(ctx["orient"][state][zs:])][-8:]
    desc = []
    for k, (idx, pv, typ) in enumerate(pts):
        real = typ if state == 1 else ("L" if typ == "H" else "H")
        heure = (m15[idx]["t"] + timedelta(hours=CHART_OFFSET_H)).strftime("%d/%m %H:%M")
        desc.append("%s %.2f (%s)%s" % ("sommet" if real == "H" else "creux", state * pv, heure,
                                         " en cours" if k == len(pts) - 1 else ""))
    print("Points détectés (heure GMT+%d) : %s" % (CHART_OFFSET_H, " | ".join(desc)))

    ev, note = scan(ctx, t)
    if not ev:
        print(note)
        return

    # Anti-doublon
    st = load_state()
    prev = st.get(side)
    if prev:
        prev_t = datetime.fromisoformat(prev)
        if last["t"] - prev_t < timedelta(minutes=15 * COOLDOWN_BARS):
            print("Signal déjà envoyé récemment.")
            return

    fib = ev["fib"]
    z = sorted([state * fib["lo"], state * fib["hi"]])
    print("Détails du signal : prix %.2f | mouvement %s %.2f, %s %.2f (élan %.1f pts depuis %.2f) | "
          "zone Fibo %.2f - %.2f | imbalance %.1f | confirmation %s : %s 
