"""소리: 현장음 + BGM(말할 때 줄임) + 합성 효과음 → -14 LUFS, 피크 -1 dBTP 이하.

효과음은 직접 합성하므로 음원 폴더에 효과음이 없어도 된다. BGM은 편집표가 고른 음원 폴더의 곡이고, 없으면 현장음과
효과음만으로 만든다.
"""

from __future__ import annotations

import re
import subprocess
import wave

import numpy as np

from ..media import run_ffmpeg, tool_path
from ..speech_align import spans_for
from .plan import WIPE, is_card, nfc, same_key

SR = 48000


def db(x):
    return 10 ** (x / 20)


def read(p, a=0, d=None):
    c = [tool_path("ffmpeg"), "-v", "error", "-ss", str(a), *(["-t", str(d)] if d else []), "-i", str(p), "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"]
    return np.frombuffer(subprocess.run(c, capture_output=True, check=True).stdout, np.float32).reshape(-1, 2).astype(np.float64)


def lufs(p):
    e = run_ffmpeg(["-nostats", "-i", str(p), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"]).stderr
    s = e[e.rindex("Summary:"):]
    return tuple(float(re.search(rf"{k}:\s+(-?[\d.]+|-inf)", s)[1]) for k in ("I", "Peak"))  # 무음이면 피크가 -inf다


# ---------- 효과음(직접 합성) ----------
def T(d): return np.arange(int(SR*d))/SR
def osc(f): return np.sin(2*np.pi*np.cumsum(f)/SR)
def lp(x,n):
    n=min(int(n),len(x)); c=np.concatenate([[0],np.cumsum(x)]); i=np.arange(len(x)); h=n//2
    return (c[np.minimum(i+n-h,len(x))]-c[np.maximum(i-h,0)])/n
def note(m,d,k=6,h=(1,.35,.12)):
    t=T(d); f=440*2**((m-69)/12); return sum(a*np.sin(2*np.pi*f*(i+1)*t) for i,a in enumerate(h))*np.exp(-t*k)*np.minimum(1,t/.004)
def place(parts,d):
    y=np.zeros(int(SR*d)); 
    for s,x in parts: i=int(s*SR); x=x[:len(y)-i]; y[i:i+len(x)]+=x
    return y
def brass(m,d,bend=0):
    t=T(d); f=440*2**((m-69+bend*(t/d)**2)/12)*(1+.006*np.sin(2*np.pi*5.5*t)); p=2*np.pi*np.cumsum(f)/SR
    return sum(np.sin(p*k)/k for k in range(1,8))*np.minimum(1,t/.03)*np.minimum(1,(d-t)/.08)*.35
rng=np.random.default_rng(7)
def sfx(k):
    if k=='pop': t=T(.16); return osc(320+900*np.exp(-t*45))*np.exp(-t*30)*.5
    if k=='pop2': t=T(.2); return osc(420+500*t/.2)*np.exp(-t*22)*np.minimum(1,t/.004)*.45
    if k=='whoosh': t=T(.7); n=rng.standard_normal(len(t)); e=np.sin(np.pi*np.clip(t/.7,0,1))**2; return (lp(n,9)-lp(n,60))*e*.75
    if k=='swish': t=T(.28); n=rng.standard_normal(len(t)); return (lp(n,4)-lp(n,24))*np.sin(np.pi*t/.28)**2*.3
    if k=='ding': return place([(0,note(88,.9,5)),(.11,note(93,1.0,4.5))],1.2)*.22
    if k=='count': return place([(i*.53,note(88,.5,7)) for i in range(3)],1.6)*.26  # 띵, 띵, 띵(0.53초 간격)
    if k=='spark': return place([(i*.055,note(m,.6,8)) for i,m in enumerate((84,88,91,96,100))],.95)*.15
    if k=='tada': return place([(0,brass(67,.13)),(.14,brass(67,.13)),(.28,brass(72,.75)),(.28,brass(76,.75)),(.28,brass(79,.75))],1.1)*.22
    if k=='fail': return place([(0,brass(58,.28)),(.30,brass(57,.28)),(.60,brass(56,.28)),(.90,brass(55,.85,-1.6))],1.8)*.42
    if k=='slide': t=T(.95); return osc(1500*np.exp(-t*1.5)+60*np.sin(2*np.pi*7*t))*np.minimum(1,t/.03)*np.minimum(1,(.95-t)/.1)*.15
    if k=='boing': t=T(.6); return osc(170+110*np.exp(-t*3)*np.sin(2*np.pi*13*t)+60*t)*np.exp(-t*5)*.34
    if k=='splash':
        y=np.zeros(int(SR*.9))
        for _ in range(26):
            s=rng.uniform(0,.5); t=T(.05); x=osc(np.full(len(t),rng.uniform(700,1900)))*np.exp(-t*90); i=int(s*SR); y[i:i+len(x)]+=x*rng.uniform(.3,1)
        return y*.28
    if k=='horn': t=T(.16); x=np.sign(osc(np.full(len(t),440.)))*.5+np.sign(osc(np.full(len(t),554.)))*.5; x=lp(x,8)*np.minimum(1,t/.01)*np.minimum(1,(.16-t)/.02); return place([(0,x),(.22,x)],.42)*.22
    if k=='run': return place([(i*.09,osc(260*np.exp(-T(.06)*18)+(60 if i%2 else 0))*np.exp(-T(.06)*45)) for i in range(11)],1.1)*.22
    if k=='drum': return place([(i*.055,(lp(rng.standard_normal(int(SR*.09)),14)*2+osc(150*np.exp(-T(.09)*9)))*np.exp(-T(.09)*38)*(.35+.65*i/22)) for i in range(23)],1.4)*.4
    if k=='siren': t=T(.5); return osc(880+260*np.sign(np.sin(2*np.pi*4*t)))*np.minimum(1,t/.01)*np.minimum(1,(.5-t)/.05)*.13
    if k=='shutter': n=lambda d,k_:rng.standard_normal(int(SR*d))*np.exp(-T(d)*k_); return place([(0,n(.05,120)),(.09,n(.09,70))],.25)*.5
    if k=='stamp': t=T(.5); return (osc(150*np.exp(-t*14)+45)*np.exp(-t*9)*.75+lp(rng.standard_normal(len(t)),5)*np.exp(-t*60)*.6)
    raise ValueError(k)


# ---------- 섞기 ----------
AUTO = 0.55  # 자막·말풍선이 뜰 때 저절로 나는 소리의 크기


def mix(b):
    """소리만 만들어 (파일, LUFS, 피크)를 돌려준다. 화면이 없어도 된다."""
    S, total, out, w, FR = b.S, b.total, b.out, b.w, b.fps
    ambient = db(b.meta.get("ambient", -11))  # 말이 없는 곳의 현장음(매장 음악 등)을 낮추는 정도
    n = int(total / FR * SR) + SR
    voice, bgm, act, fx, cache = np.zeros((n, 2)), np.zeros((n, 2)), np.zeros(n), np.zeros((n, 2)), {}

    def put(k, t, g=1.0):
        if k not in cache:
            cache[k] = sfx(k)
        i = max(0, int(t * SR))
        if i >= n:
            return  # 마무리 화면을 짧게 쓰면 뒤쪽 효과음은 영상 밖이다
        x = cache[k][:n - i]
        fx[i:i + len(x)] += x[:, None] * g

    for g in S:
        t0, sp, fz = g["t0"] / FR, g.get("sp", 1), g.get("fz", 0)
        end = t0 + g["n"] / FR
        L = lambda t: t0 + (t - g["a"]) / sp
        if g.get("wipe"):
            put("whoosh", t0 - WIPE)
        if g["clip"] == "TITLE":
            for i in range(4):
                put("pop", t0 + 0.3 + i * 0.06, 0.6)
                put("pop2", t0 + 0.75 + i * 0.06, 0.6)
            put("tada", t0 + 1.5, 0.9)
        elif g["clip"] == "END":
            for i in range(len(b.meta["pola"])):
                t = t0 + 0.35 + i * (0.2 if len(b.meta["pola"]) > 4 else 0.45)
                put("pop", t, 0.8)
                put("shutter", t, 0.25)
            put("spark", t0 + 2.4)
        elif is_card(g["clip"]):
            put("pop2", t0 + 0.3, 0.7)
            put("ding", t0 + 0.65, 0.8)
        if is_card(g["clip"]):
            continue
        if g.get("newcard"):
            put("swish", t0 + (0.3 if g.get("wipe") else 0.1), 0.8)
        for r in g.get("bubs", []):
            put("pop", L(r[0]), AUTO)
        for r in g.get("caps", []):
            put("pop2", L(r[0]), AUTO)
        for t, k in g.get("sfx", []):
            put(k, L(t))
        if fz:
            put("stamp" if "nm" in g else g.get("fzsfx", "ding"), end - fz)
            if "nm" in g:
                put("spark", end - fz + 0.15, 0.7)
        if sp != 1 or g.get("mute") or not w.clips[g["clip"]].get("has_audio", True):
            continue  # 빨리 감기와 mute 구간은 현장음을 뺀다
        a = read(w.edit / f"wav/{g['clip']}.wav", g["a"], g["b"] - g["a"])
        m = len(a)
        ac = np.zeros(m)
        for u, v in spans_for(w.ws, w.clips[g["clip"]]):
            i, j = int((u - 0.12 - g["a"]) * SR), int((v + 0.2 - g["a"]) * SR)
            if j > 0 and i < m:
                ac[max(0, i):min(m, j)] = 1
        e = np.sqrt(lp((a ** 2).mean(1), SR // 4) + 1e-12)
        ac = np.maximum(ac, e > np.median(e) * db(5))  # 웃음·환호·울음도 살린다
        ref = np.sqrt(np.mean((a[ac > 0] if ac.sum() > SR * 0.4 else a) ** 2) + 1e-12)
        gain = np.clip(db(-19) / ref, db(-10), db(10))
        ac = np.clip(lp(ac, int(SR * 0.25)), 0, 1)
        a = a * (gain * (ambient + (1 - ambient) * ac))[:, None]
        e = np.sqrt(lp((a ** 2).mean(1), SR // 5) + 1e-12)
        a *= lp(np.minimum(1, db(-15) / e), SR // 10)[:, None]
        a = np.tanh(a * 1.1) / 1.1
        f = min(int(0.03 * SR), m // 2)
        a[:f] *= np.linspace(0, 1, f)[:, None]
        f = min(int((0.12 if fz else 0.03) * SR), m // 2)
        a[-f:] *= np.linspace(1, 0, f)[:, None]
        i = int(t0 * SR)
        a = a[:n - i]
        voice[i:i + len(a)] += a
        act[i:i + len(a)] = np.maximum(act[i:i + len(a)], ac[:len(a)])
    # BGM: 구간에 적은 곡을 다음 곡이 나올 때까지 튼다. 'off'면 끈다
    z = [(g["t0"] / FR, g["bgm"], g.get("at", 0)) for g in S if "bgm" in g] + [(total / FR, None, 0)]
    for (t, f, at), (u, _, _) in zip(z, z[1:]):
        if f == "off":
            continue
        path = b.music[nfc(f)]
        loud, _ = lufs(path)
        d = u - t + 0.5
        x = read(path, at, d)
        while len(x) < d * SR - SR * 0.2:  # 모자라면 처음부터 이어 튼다
            more = read(path, 0, d - len(x) / SR)
            if not len(more):
                break
            x = np.concatenate([x, more])
        i = int(max(0, t - 0.15) * SR)
        x = (x * db(-20 - loud))[:n - i]
        p, q = min(int(0.15 * SR), len(x)), min(int(0.6 * SR), len(x))
        x[:p] *= np.linspace(0, 1, p)[:, None]
        x[-q:] *= np.linspace(1, 0, q)[:, None]
        bgm[i:i + len(x)] += x
        print(f"BGM {t:.1f}~{u:.1f}초 {f} ({loud:.1f} LUFS)")
    bgm *= (1 - (1 - db(-8)) * np.clip(lp(act, SR // 2), 0, 1))[:, None]
    for g in S:
        if g.get("fzsfx") == "fail":  # '실패' 정지 화면에서는 BGM을 뚝 끊는다
            e = (g["t0"] + g["n"]) / FR
            m = np.ones(n)
            m[int((e - g["fz"]) * SR):int((e - 0.15) * SR)] = 0
            bgm *= lp(m, SR // 20)[:, None]
    snd = (voice + bgm + fx * 0.72)[:int(total / FR * SR)]
    fo = min(int(1.2 * SR), len(snd))
    snd[-fo:] *= np.linspace(1, 0, fo)[:, None]
    snd /= max(1, np.abs(snd).max() / 0.98)
    wavp = out / "mix.wav"
    with wave.open(str(wavp), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes((snd * 32767).astype("<i2").tobytes())
    gain = min(40, -14 - lufs(wavp)[0])  # 거의 무음인 영상을 지나치게 키우지 않는다
    aac = out / "mix.m4a"
    for lim in (-2, -2.6, -3.2, -4):  # 압축 뒤 피크가 -1 dBTP를 넘으면 더 낮게 막는다
        run_ffmpeg(["-v", "error", "-i", str(wavp), "-af", f"volume={gain:.2f}dB,aresample=192000,alimiter=limit={db(lim):.4f}:level=false:attack=4:release=60,aresample=48000",
                        "-c:a", "aac", "-b:a", "256k", str(aac)])
        r = lufs(aac)
        if r[1] <= -1:
            break
    return aac, *r


def mux(b, made):
    aac, loud, peak = made
    final, kf = b.out / "final.mp4", b.out / "final.key"
    kf.unlink(missing_ok=True)
    run_ffmpeg(["-v", "error", "-i", str(b.out / "video.mp4"), "-i", str(aac), "-map", "0:v", "-map", "1:a", "-c", "copy", "-movflags", "+faststart", str(final)])
    if same_key(b.out / "video.key", b.key):  # 화면도 지금 편집표로 만든 것일 때만 지문을 남긴다
        kf.write_text(b.key, encoding="utf-8")
    else:
        print("화면이 지금 편집표와 다릅니다. 내보내기 전에 화면부터 다시 만드세요")
    print(f"완성 {final}: {loud:.1f} LUFS, 피크 {peak:.1f} dBTP")
