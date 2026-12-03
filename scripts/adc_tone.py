#!/usr/bin/env python3
"""Functional check of an ADC layout: a sine at the analog input, the digital output, and a picture of both (evaluation only).

  python scripts/adc_tone.py run  <design> <out dir> [sch] [<view>=<netlist of the whole converter> ...]
  python scripts/adc_tone.py plot <out dir> [--title "..."]

`run` starts the tone record of the dataset bench (eval_set/tools/adc_testbench) on every view in parallel: `sch` is the
bench's schematic, `<view>=<netlist>` replaces the top cell by that netlist (a whole extracted layout, or the flat schematic with
ONE block extracted as written by the block measurement: runs/<design>/<run>/blocks/<block>/measure_*/sim/module_pex.spice).
The record keeps the waveforms (scripts/adc_tone_drivers/<driver>.py; the dataset's own task keeps only the decisions).
`plot` writes <out>/<view>_tone.png per view, <out>/tone_compare.png and <out>/tone_summary.json:
input and reconstructed output, a close-up of input / bit stream / parallel output words, the output spectrum with SNDR and
ENOB, and the check that the parallel words carry the same bits as the quantiser.

Environment: SIM_NPER (clock periods, default the bench's), OLA_TONE_DB (level in dBFS), OLA_TONE_TIMEOUT (seconds per view).
"""
import json, os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def run_view(design, view, out, netlist=None):
    from ola import adcsim as AS
    B = AS.bench()
    sp = B.spec(design)
    d = sp["driver"]
    adapter = os.path.join(ROOT, "scripts", "adc_tone_drivers", d["design"] + ".py")
    if not os.path.exists(adapter):
        return {"error": f"no tone adapter for the bench driver '{d['design']}' (scripts/adc_tone_drivers/)"}
    out = os.path.abspath(out)
    os.makedirs(out, exist_ok=True)
    B.ensure_models()
    for g in ("adc_sizing", "dac"):
        os.makedirs(os.path.join(B.SRC, g, "paper_designs", "work", "slots"), exist_ok=True)
    mode = "sch" if netlist is None else "post"
    env = dict(os.environ, ADCB_SRC=B.SRC, ADCB_NGSPICE=B.ngspice(), ADCB_OUT=out, PYTHONDONTWRITEBYTECODE="1", SIM_NOCOPY="1",
               ADC_NPAR="1", ADC_MAX_SIM=os.environ.get("ADC_MAX_SIM", "48"),
               OLA_TONE_DRIVER=os.path.join(B.SRC, "adc", "flow", "designs", d["design"], "sim_adc.py"))
    for k in ("ADC_PEX", "ADC_PEX_CELLS", "ADC_PEX_SUBCKT", "ADC_PEX_NODEMAP", "ADC_PEX_MAP", "DUT_PEX", "ADC_SIMTAG", "SIM_TAG", "DUT_TAG"):
        env.pop(k, None)
    try:
        extra = B._handover(design, sp, mode, {sp["top_cell"]: netlist} if netlist else None, AS.nodemap(design), out, env)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {str(e)[:400]}"}
    t0 = time.time()
    limit = float(os.environ.get("OLA_TONE_TIMEOUT", str(8 * 3600)))
    log = os.path.join(out, f"{mode}_tone.log")
    with open(log, "w") as f:
        pr = subprocess.Popen([sys.executable, adapter, d["variant"], mode] + extra, cwd=out, env=env, stdout=f, stderr=subprocess.STDOUT,
                              start_new_session=True)
        try:
            pr.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            import signal
            try:
                os.killpg(pr.pid, signal.SIGKILL)
            except OSError:
                pass
            pr.wait()
            return {"error": f"TIMEOUT after {limit:.0f} s", "log": log}
    res = {"seconds": round(time.time() - t0, 1), "log": log, "view": view, "netlist": netlist}
    jf = os.path.join(out, f"{mode}_tone.json")
    if os.path.exists(jf) and os.path.getmtime(jf) >= t0 - 1:
        res["result"] = jf
    else:
        res["error"] = (open(log).read().strip().splitlines() or ["no output"])[-1][:400]
    return res


def cmd_run(a):
    design, out = a[0], os.path.abspath(a[1])
    views = [(x, None) if "=" not in x else tuple(x.split("=", 1)) for x in a[2:]] or [("sch", None)]
    os.makedirs(out, exist_ok=True)
    with ThreadPoolExecutor(max_workers=len(views)) as ex:
        rs = list(ex.map(lambda v: (v[0], run_view(design, v[0], os.path.join(out, v[0]), os.path.abspath(v[1]) if v[1] else None)), views))
    old = {}
    f = os.path.join(out, "tone_runs.json")
    if os.path.exists(f):
        old = json.load(open(f))
    old.update({"design": design, "views": {**old.get("views", {}), **dict(rs)}})
    json.dump(old, open(f, "w"), indent=1)
    for v, r in rs:
        print(v, json.dumps({k: r.get(k) for k in ("seconds", "error", "result")}))


# ---------------------------------------------------------------------------------------------------------------- the picture
def _words(t, W, bits, tedge, vdd):
    """The parallel output: the DOi sampled just before each rising edge of LE, and where each DOi's sequence is found in the
    quantiser's bit stream (offset in clock periods). -> dict or None (no parallel output in this record)."""
    import numpy as np
    if "LE" not in W or not all(f"DO{i}" in W for i in range(4)):
        return None
    le = W["LE"].astype(float)
    i = np.where((le[:-1] < vdd / 2) & (le[1:] >= vdd / 2))[0]
    tl = t[i]
    tl = tl[(tl > tedge[0]) & (tl < tedge[-1])]
    if len(tl) < 16:
        return {"words": int(len(tl)), "note": "LE does not toggle"}
    T = float(np.median(np.diff(tedge)))
    per = float(np.median(np.diff(tl)) / T)
    ts = tl[1:] - 0.25 * T                                   # the word that was valid during the LE period before this edge
    out = {"words": int(len(ts)), "le_period_in_clock_periods": round(per, 3), "lanes": {}}
    kk = np.searchsorted(tedge, ts) - 1                       # index of the last decision before each word sample
    serial = np.zeros(len(bits), dtype=int)
    cover = np.zeros(len(bits), dtype=bool)
    for ln in range(4):
        w = np.where(np.interp(ts, t, W[f"DO{ln}"].astype(float)) > vdd / 2, 1, -1)
        best = None
        for off in range(-16, 3):                             # the lane carries decision kk + off
            j = kk + off
            ok = (j >= 0) & (j < len(bits))
            if ok.sum() < 8:
                continue
            for sgn in (1, -1):
                mt = float(((sgn * w[ok]) == bits[j[ok]]).mean())
                if best is None or mt > best[0]:
                    best = (mt, off, sgn, int(ok.sum()))
        out["lanes"][f"DO{ln}"] = {"match": round(best[0], 5), "decision_offset": best[1], "inverted": best[2] < 0, "words_compared": best[3]}
        j = kk + best[1]
        ok = (j >= 0) & (j < len(bits))
        serial[j[ok]] = best[2] * w[ok]
        cover[j[ok]] = True
    offs = sorted(v["decision_offset"] for v in out["lanes"].values())
    out["offsets_distinct_and_consecutive"] = offs == list(range(offs[0], offs[0] + 4))
    out["all_bits_match"] = all(v["match"] == 1.0 for v in out["lanes"].values())
    out["share_of_decisions_carried"] = round(float(cover.mean()), 4)
    out["_serial"], out["_cover"], out["_ts"] = serial, cover, ts
    return out


def _load(folder):
    import numpy as np
    for mode in ("sch", "post"):
        j, z = os.path.join(folder, f"{mode}_tone.json"), os.path.join(folder, f"{mode}_tone.npz")
        if os.path.exists(j) and os.path.exists(z):
            return json.load(open(j)), np.load(z)
    return None, None


def plot_view(folder, name, png, title=""):
    import numpy as np
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    J, Z = _load(folder)
    if J is None:
        return None
    t, bits, te = Z["t"], Z["bits"], Z["tedge"]
    W = {k: Z[k] for k in Z.files if k not in ("t", "bits", "tedge", "u", "X")}
    vdd = 1.8
    fs, fin, bw, n = J["fosd"], J["fin"], J["bw"], len(bits)
    T = 1 / fs
    words = _words(t, W, bits, te, vdd)
    summ = {k: J.get(k) for k in ("sndr", "snr", "thd", "sfdr_harm", "sfdr_spur", "out_dBFS", "fc", "power_total_W", "decisions", "transitions", "mean",
                                  "metrics_error", "timing_error", "nper", "db", "fin", "wall")}
    if J.get("sndr") is not None:
        summ["enob_bits"] = round((J["sndr"] - 1.76) / 6.02, 2)
    fig, ax = plt.subplots(4, 1, figsize=(12.5, 14.5), gridspec_kw={"height_ratios": [1.1, 1.0, 1.0, 1.3]})
    # (a) input and the output after the decimation filter (ideal brick wall at the signal band)
    vin = (W["VIP"].astype(float) - W["VIN"].astype(float)) if "VIP" in W else None
    B = np.fft.rfft(bits.astype(float))
    kb = int(np.floor(bw * n / fs))
    Bf = B.copy()
    Bf[kb + 1:] = 0
    rec = np.fft.irfft(Bf, n)
    a = ax[0]
    if vin is not None:
        vs = np.interp(te, t, vin)                               # the input at the sampling edges
        vs = vs - vs.mean()
        k1 = int(round(fin * n / fs))
        g = (np.fft.rfft(vs)[k1] / B[k1]) if abs(B[k1]) > 0 else 1.0          # complex gain: amplitude and delay of the loop at the tone
        Bg = Bf * g
        Bg[0] = 0
        rec_v = np.fft.irfft(Bg, n)
        a.plot((te - te[0]) * 1e6, vs * 1e3, color="#1f77b4", lw=1.6, label="analog input VIP - VIN at the sampling edges (mV)")
        a.plot((te - te[0]) * 1e6, rec_v * 1e3, color="#d62728", lw=1.0, ls="--", label=f"digital output, low-pass filtered to {bw / 1e6:.1f} MHz and scaled to the input")
        err = rec_v - vs
        summ["reconstruction_error_rms_mV"] = round(float(np.sqrt(np.mean(err ** 2))) * 1e3, 3)
        summ["input_amplitude_mV"] = round(float((vs.max() - vs.min()) / 2) * 1e3, 2)
        a2 = a.twinx()
        a2.plot((te - te[0]) * 1e6, err * 1e3, color="#7f7f7f", lw=0.6, alpha=0.8)
        a2.set_ylabel("difference (mV), grey")
        lim = max(1.0, 4 * summ["reconstruction_error_rms_mV"])
        a2.set_ylim(-lim, lim)
    else:
        a.plot((te - te[0]) * 1e6, rec, color="#d62728", lw=1.0, label="digital output, low-pass filtered")
    a.set_xlabel("time (us)")
    a.set_ylabel("mV")
    a.set_title(f"(a) whole record: {n} clock periods at {fs / 1e6:.0f} MHz, input tone {fin / 1e6:.3f} MHz at {J['db']:g} dBFS", loc="left", fontsize=10)
    a.legend(loc="upper right", fontsize=8)
    a.grid(alpha=0.3)
    # (b) close-up: input, loop-filter output, the bit stream
    k0 = max(0, min(n - 130, n // 3))
    ka = min(n - 1, k0 + 120)
    sel = (t >= te[k0]) & (t <= te[ka])
    tt = (t[sel] - te[k0]) * 1e9
    a = ax[1]
    if vin is not None:
        a.plot(tt, vin[sel] * 1e3, color="#1f77b4", lw=1.6, label="analog input (mV)")
    if "xdut_o3p" in W and "xdut_o3n" in W:
        a.plot(tt, (W["xdut_o3p"][sel].astype(float) - W["xdut_o3n"][sel]) * 1e3, color="#2ca02c", lw=0.9, label="loop-filter output o3p - o3n (mV)")
    a.set_ylabel("mV")
    a.legend(loc="upper left", fontsize=8)
    a.grid(alpha=0.3)
    a3 = a.twinx()
    a3.step((te[k0:ka + 1] - te[k0]) * 1e9, bits[k0:ka + 1], where="post", color="#d62728", lw=1.0)
    a3.set_ylim(-4.5, 1.3)
    a3.set_yticks([-1, 1])
    a3.set_ylabel("quantiser decision (red)")
    a.set_title(f"(b) close-up of 120 clock periods: {int((bits[k0:ka] > 0).sum())} ones, {int((bits[k0:ka] < 0).sum())} zeros (the density of ones follows the input)", loc="left", fontsize=10)
    a.set_xlabel("time (ns)")
    # (c) the pins: Q and the parallel words
    a = ax[2]
    k0c, kac = k0, min(n - 1, k0 + 40)
    selc = (t >= te[k0c]) & (t <= te[kac])
    ttc = (t[selc] - te[k0c]) * 1e9
    rows = [("xdut_q", "Q (quantiser)"), ("xdut_qrx", "QRX (retimed)"), ("LE", "LE"), ("DO0", "DO0"), ("DO1", "DO1"), ("DO2", "DO2"), ("DO3", "DO3")]
    rows = [(k, lb) for k, lb in rows if k in W]
    for i, (k, lb) in enumerate(rows):
        a.plot(ttc, W[k][selc].astype(float) / vdd * 0.8 + (len(rows) - 1 - i), lw=0.9, color="#d62728" if k == "xdut_q" else "#1f77b4" if k.startswith("DO") else "#555555")
    a.set_yticks([len(rows) - 1 - i + 0.4 for i in range(len(rows))])
    a.set_yticklabels([lb for _, lb in rows], fontsize=8)
    a.set_xlabel("time (ns)")
    a.grid(alpha=0.3, axis="x")
    if words and "lanes" in words:
        txt = ", ".join(f"{k}: {100 * v['match']:.2f} % (decision {v['decision_offset']:+d})" for k, v in words["lanes"].items())
        a.set_title(f"(c) digital pins, 40 clock periods. Each parallel output against the quantiser's decisions over {words['words']} words "
                    f"(share equal, and which decision it carries):\n{txt}", loc="left", fontsize=9)
        summ["parallel_output"] = {k: v for k, v in words.items() if not k.startswith("_")}
    else:
        a.set_title("(c) digital pins, 40 clock periods" + (f" ({words.get('note')})" if words else " (this record has no parallel output probes)"), loc="left", fontsize=10)
        summ["parallel_output"] = {k: v for k, v in (words or {}).items() if not k.startswith("_")} or None
    # (d) spectrum of the bit stream
    a = ax[3]
    w = np.hanning(n)
    X = np.abs(np.fft.rfft((bits - bits.mean()) * w)) ** 2
    f = np.arange(len(X)) * fs / n
    k1 = int(round(fin * n / fs))
    ref = X[k1 - 3:k1 + 4].sum()
    dB = 10 * np.log10(np.maximum(X, 1e-30) / ref)
    a.semilogx(f[1:] / 1e6, dB[1:], color="#1f77b4", lw=0.7, label="quantiser bit stream")
    if words and words.get("_cover") is not None and words["_cover"].mean() > 0.9:
        s2 = np.where(words["_cover"], words["_serial"], bits).astype(float)
        X2 = np.abs(np.fft.rfft((s2 - s2.mean()) * w)) ** 2
        a.semilogx(f[1:] / 1e6, 10 * np.log10(np.maximum(X2[1:], 1e-30) / ref), color="#ff7f0e", lw=0.5, alpha=0.8, label="bits read back from DO0..DO3")
        try:
            sys.path.insert(0, os.path.dirname(J.get("audit", {}).get("bench", "")) or ".")
        except Exception:
            pass
        sb = 3
        sig = X2[k1 - sb:k1 + sb + 1].sum()
        band = X2[sb + 1:kb + 1].sum()
        summ["sndr_of_bits_from_parallel_output_raw_dB"] = round(float(10 * np.log10(sig / max(band - sig, 1e-30))), 2)
        sig1 = X[k1 - sb:k1 + sb + 1].sum()
        band1 = X[sb + 1:kb + 1].sum()
        summ["sndr_of_quantiser_bits_raw_dB"] = round(float(10 * np.log10(sig1 / max(band1 - sig1, 1e-30))), 2)
    a.axvline(bw / 1e6, color="k", ls=":", lw=1)
    a.text(bw / 1e6 * 1.05, -8, f"signal band {bw / 1e6:.1f} MHz", fontsize=8)
    for h in range(2, 6):
        if h * k1 <= kb:
            a.plot([h * fin / 1e6], [10 * np.log10(X[h * k1 - 3:h * k1 + 4].sum() / ref)], "v", color="#d62728", ms=5)
    a.set_ylim(-140, 5)
    a.set_xlim(fs / n / 1e6 * 2, fs / 2e6)
    a.set_xlabel("frequency (MHz)")
    a.set_ylabel("dB relative to the tone")
    a.grid(alpha=0.3, which="both")
    a.legend(loc="lower right", fontsize=8)
    if J.get("sndr") is not None:
        a.set_title(f"(d) output spectrum (Hann, {n} points): in-band SNDR {J['sndr']:.2f} dB = {summ['enob_bits']:.2f} bits, SNR {J['snr']:.2f} dB, THD {J['thd']:.2f} dB,\n"
                    f"SFDR {J['sfdr_harm']:.1f} dB (harmonics: red marks), output {J['out_dBFS']:.2f} dBFS", loc="left", fontsize=10)
    else:
        a.set_title(f"(d) output spectrum: no in-band metrics ({J.get('metrics_error')})", loc="left", fontsize=10)
    fig.suptitle((title + " | " if title else "") + f"view: {name}   power {1e3 * J['power_total_W']:.2f} mW   {J['transitions']} bit changes in {J['decisions']} decisions",
                 fontsize=11, y=0.995)
    fig.tight_layout()
    fig.savefig(png, dpi=110)
    plt.close(fig)
    summ["picture"] = png
    return summ, (f, dB, bits, te, t, W)


def cmd_plot(a):
    import numpy as np
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    out = os.path.abspath(a[0])
    title = a[a.index("--title") + 1] if "--title" in a else ""
    S, keep = {}, {}
    for v in sorted(os.listdir(out)):
        if not os.path.isdir(os.path.join(out, v)):
            continue
        r = plot_view(os.path.join(out, v), v, os.path.join(out, f"{v}_tone.png"), title)
        if r:
            S[v], keep[v] = r
    if len(keep) > 1 and "sch" in keep:
        fig, ax = plt.subplots(2, 1, figsize=(12.5, 8.5))
        col = dict(zip(keep, ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e"]))
        for v, (f, dB, bits, te, t, W) in keep.items():
            ax[0].semilogx(f[1:] / 1e6, dB[1:], lw=0.6, color=col[v], alpha=0.85,
                           label=f"{v}: SNDR {S[v]['sndr']:.2f} dB, {S[v].get('enob_bits')} bits" if S[v].get("sndr") is not None else f"{v}: no metrics")
        ax[0].set_ylim(-140, 5)
        ax[0].set_xlabel("frequency (MHz)")
        ax[0].set_ylabel("dB relative to the tone")
        ax[0].grid(alpha=0.3, which="both")
        ax[0].legend(fontsize=9, loc="lower right")
        ax[0].set_title("Output spectra of the views", loc="left", fontsize=10)
        b0 = keep["sch"][2]
        for v, (f, dB, bits, te, t, W) in keep.items():
            if v == "sch":
                continue
            m = min(len(b0), len(bits))
            same = float((b0[:m] == bits[:m]).mean())
            S[v]["decisions_equal_to_schematic"] = round(same, 4)
            first = int(np.argmax(b0[:m] != bits[:m])) if same < 1 else None
            S[v]["first_different_decision"] = first
            ax[1].plot(np.cumsum(b0[:m] != bits[:m]), color=col[v], lw=1.0, label=f"{v}: {100 * same:.2f} % of the decisions equal to the schematic's" + (f", first difference at decision {first}" if first is not None else ""))
        ax[1].set_xlabel("decision number")
        ax[1].set_ylabel("decisions that differ (running count)")
        ax[1].grid(alpha=0.3)
        ax[1].legend(fontsize=9, loc="upper left")
        ax[1].set_title("Decisions against the schematic's (a delta-sigma loop is chaotic: after the first difference the streams part, the spectrum is what counts)", loc="left", fontsize=10)
        fig.suptitle(title, fontsize=11)
        fig.tight_layout()
        fig.savefig(os.path.join(out, "tone_compare.png"), dpi=110)
        plt.close(fig)
    json.dump(S, open(os.path.join(out, "tone_summary.json"), "w"), indent=1, default=float)
    for v, s in S.items():
        print(v, json.dumps({k: s.get(k) for k in ("sndr", "enob_bits", "thd", "sfdr_harm", "power_total_W", "reconstruction_error_rms_mV", "decisions_equal_to_schematic",
                                                   "sndr_of_bits_from_parallel_output_raw_dB", "sndr_of_quantiser_bits_raw_dB")}, default=float))
        if s.get("parallel_output"):
            print("   parallel output:", json.dumps(s["parallel_output"])[:600])


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) >= 3 and a[0] == "run":
        cmd_run(a[1:])
    elif len(a) >= 2 and a[0] == "plot":
        cmd_plot(a[1:])
    else:
        sys.exit(__doc__)
