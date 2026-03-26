"""
Maxvolt Energy: BMS Live Monitor
极空 BMS RS485 Modbus V1.1

Register map from official manual (base 0x1200):
  0x0000  CellVol0-31   UINT16 x32  mV       (64 bytes)
  0x0040  CellSta       UINT32      BIT
  0x0044  CellVolAve    UINT16      mV
  0x0046  CellVdifMax   UINT16      mV
  0x0048  MaxVolCellNbr UINT8 / MinVolCellNbr UINT8
  0x004A  CellWireRes0-31 UINT16 x32 mOhm    (64 bytes)
  0x008A  TempMos       INT16       0.1C
  0x008C  CellWireResSta UINT32     BIT
  0x0090  BatVol        UINT32      mV
  0x0094  BatWatt       UINT32      mW
  0x0098  BatCurrent    INT32       mA
  0x009C  TempBat1      INT16       0.1C
  0x009E  TempBat2      INT16       0.1C
  0x00A0  AlarmStatus   UINT32      BIT
  0x00A4  BalanCurrent  INT16       mA
  0x00A6  BalanSta UINT8 / SOC UINT8
  0x00A8  SOCCapRemain  INT32       mAH
  0x00AC  SOCFullCharge UINT32      mAH
  0x00B0  SOCCycleCount UINT32
  0x00B4  SOCCycleCap   UINT32      mAH
  0x00B8  SOH UINT8 / Precharge UINT8
  0x00BC  RunTime       UINT32      S
  0x00F8  TempBat3      INT16       0.1C
  0x00FA  TempBat4      INT16       0.1C

Strategy: Read in 2 blocks to stay within Modbus 125-register limit
  Block A: 0x1200+0x0000, count=100 → cells + wire res + temps + pack data + SOC
  Block B: 0x1200+0x0090, count=40  → BatVol + BatWatt + BatCurrent + temps + SOC + stats

Install: pip install pyserial streamlit pandas plotly numpy
Run:     streamlit run bms_final.py
"""

import struct, time, serial, serial.tools.list_ports
from datetime import datetime
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from streamlit_autorefresh import st_autorefresh

st.set_page_config(
    page_title="Maxvolt Energy: BMS Live Monitor",
    page_icon="🔋", layout="wide",
    initial_sidebar_state="expanded",
)

DEFAULTS = {
    "running": False, "ser": None, "history": [],
    "recording": False, "recorded": [], "sel": "Pack Voltage",
    "ncells": 20, "night_mode": True, "conn_error": "",
    "last_error": "", "read_errors": 0,
    "_dbg_resp_len": 0, "_dbg_resp_hex": "(no data yet)",
}
for k, v in DEFAULTS.items():
    if k not in st.session_state:
        st.session_state[k] = v

NIGHT = {
    "app_bg": "#0A0E17", "card_bg": "#111827", "card_bdr": "#1E2433",
    "plot_bg": "#0D1117", "grid": "#1E2433", "text_pri": "#E6EDF3",
    "text_sec": "#9CA3AF", "text_tri": "#4B5563", "sidebar": "#111827",
    "conn_box": "#1E2433",
}
DAY = {
    "app_bg": "#F0F4F8", "card_bg": "#FFFFFF", "card_bdr": "#D1D9E0",
    "plot_bg": "#F8FAFC", "grid": "#E2E8F0", "text_pri": "#1A202C",
    "text_sec": "#4A5568", "text_tri": "#718096", "sidebar": "#FFFFFF",
    "conn_box": "#EDF2F7",
}
TH = NIGHT if st.session_state.night_mode else DAY

st.markdown(f"""<style>
.stApp,[data-testid="stAppViewContainer"]{{background:{TH['app_bg']};}}
.block-container{{padding:1rem 1.5rem!important;}}
[data-testid="stSidebar"]{{background:{TH['sidebar']};}}
header[data-testid="stHeader"]{{background:transparent;}}
.hdr{{display:flex;align-items:center;justify-content:space-between;
    padding:10px 0 14px;border-bottom:1px solid {TH['card_bdr']};margin-bottom:16px;}}
.hdr-title{{font-size:21px;font-weight:800;color:{TH['text_pri']};}}
.hdr-sub{{font-size:12px;color:{TH['text_tri']};margin-top:3px;}}
.bdg-live{{display:inline-flex;align-items:center;gap:6px;padding:4px 13px;
    background:#0d2318;border:1px solid #1a4a2e;border-radius:20px;
    font-size:11px;font-weight:700;color:#3FB950;}}
.bdg-stop{{display:inline-flex;align-items:center;gap:6px;padding:4px 13px;
    background:#1c0808;border:1px solid #3d1010;border-radius:20px;
    font-size:11px;font-weight:700;color:#F85149;}}
.bdg-rec{{display:inline-flex;align-items:center;gap:6px;padding:4px 13px;
    background:#2d0000;border:1px solid #7f1d1d;border-radius:20px;
    font-size:11px;font-weight:700;color:#EF4444;animation:blink 1s ease-in-out infinite;}}
.bdot{{width:7px;height:7px;border-radius:50%;background:currentColor;
    display:inline-block;animation:blink 1.4s ease-in-out infinite;}}
@keyframes blink{{0%,100%{{opacity:1}}50%{{opacity:.2}}}}
.kpi-row{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:14px;}}
.kpi{{background:{TH['card_bg']};border-radius:14px;border:1.5px solid {TH['card_bdr']};
    padding:15px 18px;position:relative;overflow:hidden;}}
.kpi-bar{{height:3px;border-radius:14px 14px 0 0;position:absolute;top:0;left:0;right:0;}}
.kpi-lbl{{font-size:10px;font-weight:700;letter-spacing:1px;text-transform:uppercase;
    color:{TH['text_tri']};margin-bottom:7px;margin-top:4px;}}
.kpi-val{{font-size:27px;font-weight:700;color:{TH['text_pri']};font-family:'SF Mono',monospace;}}
.kpi-unit{{font-size:13px;color:{TH['text_sec']};margin-left:3px;}}
.kpi-hint{{font-size:10px;color:{TH['text_tri']};margin-top:3px;}}
.sec{{font-size:10px;font-weight:700;letter-spacing:1px;text-transform:uppercase;
    color:{TH['text_tri']};margin:12px 0 7px;display:block;}}
.conn-box{{background:{TH['conn_box']};border-radius:10px;padding:11px 13px;margin:8px 0;font-size:12px;}}
.err-box{{background:#1c0808;border:1px solid #7f1d1d;border-radius:10px;
    padding:10px 13px;margin:8px 0;font-size:12px;color:#F87171;}}
button[data-testid="baseButton-primary"]{{background:#4F46E5!important;color:white!important;
    border-radius:10px!important;font-weight:700!important;border:none!important;}}
button[data-testid="baseButton-primary"] p,
button[data-testid="baseButton-primary"] span{{color:white!important;}}
button[data-testid="baseButton-secondary"]{{background:{TH['card_bg']}!important;
    border:1.5px solid {TH['card_bdr']}!important;color:{TH['text_pri']}!important;
    border-radius:10px!important;font-weight:600!important;}}
button[data-testid="baseButton-secondary"] p,
button[data-testid="baseButton-secondary"] span{{color:{TH['text_pri']}!important;}}
[data-testid="stSidebar"] p,[data-testid="stSidebar"] span,
[data-testid="stSidebar"] label,[data-testid="stSidebar"] h2,
[data-testid="stSidebar"] h3{{color:{TH['text_pri']}!important;}}
[data-testid="stSidebar"] .stCaption p{{color:{TH['text_sec']}!important;}}
[data-testid="stSidebar"] input,
[data-testid="stSidebar"] [data-baseweb="select"] div,
[data-testid="stSidebar"] [data-baseweb="select"] span{{
    background:{TH['card_bg']}!important;color:{TH['text_pri']}!important;
    border-color:{TH['card_bdr']}!important;}}
[data-testid="stSidebar"] hr{{border-color:{TH['card_bdr']}!important;opacity:0.4;}}
p,li{{color:{TH['text_pri']};}}
[data-testid="stMetric"] label{{color:{TH['text_tri']}!important;font-size:12px!important;}}
[data-testid="stMetricValue"] > div{{color:{TH['text_pri']}!important;}}
</style>""", unsafe_allow_html=True)

# ── Protocol helpers ──────────────────────────────────────────────────────────
def crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc.to_bytes(2, 'little')

def build_req(slave, start_reg, count):
    """Build Modbus FC03 request."""
    req = bytearray([
        slave, 0x03,
        (start_reg >> 8) & 0xFF, start_reg & 0xFF,
        (count >> 8) & 0xFF, count & 0xFF,
    ])
    req += crc16(req)
    return bytes(req)

def read_regs(ser, slave, start_reg, count):
    """
    Send FC03 request, return list of register values (UINT16 each).
    Raises IOError on failure.
    """
    ser.reset_input_buffer()
    req = build_req(slave, start_reg, count)
    ser.write(req)
    # Expected response: [slave][0x03][byte_count][data...][crc_lo][crc_hi]
    expected = 3 + count * 2 + 2
    resp = ser.read(expected)

    st.session_state["_dbg_resp_len"] = len(resp)
    st.session_state["_dbg_resp_hex"] = resp.hex(" ") if resp else "(empty)"

    if len(resp) < 5:
        raise IOError(f"Too short: {len(resp)} bytes (need {expected})")
    if resp[0] != slave:
        raise IOError(f"Wrong slave in response: {resp[0]} != {slave}")
    if resp[1] == 0x83:  # error response
        raise IOError(f"BMS error code: {resp[2]:#04x}")
    if resp[1] != 0x03:
        raise IOError(f"Unexpected function code: {resp[1]:#04x}")

    byte_count = resp[2]
    if byte_count != count * 2:
        raise IOError(f"Wrong byte count: {byte_count} (expected {count*2})")

    regs = []
    for i in range(count):
        off = 3 + i * 2
        regs.append((resp[off] << 8) | resp[off + 1])
    return regs

def _i16(v):
    return struct.unpack('>h', struct.pack('>H', v & 0xFFFF))[0]

def _i32(hi, lo):
    v = (hi << 16) | lo
    return struct.unpack('>i', struct.pack('>I', v))[0]

def _u32(hi, lo):
    return (hi << 16) | lo

def read_bms(ser, slave, nc):
    """
    Read all BMS data using official register map from 极空 V1.1 manual.

    All addresses are offsets from base 0x1200.

    Block 1: 0x1200 + 0x0000, count=100 (registers 0x1200..0x1263)
      Covers: cells[0-31], CellSta, CellVolAve, CellVdifMax,
              MaxMinCellNbr, CellWireRes[0-31], TempMos,
              CellWireResSta, BatVol, BatWatt

    Block 2: 0x1200 + 0x004C, count=50 (registers 0x124C..0x127D)
      Covers: BatCurrent, TempBat1/2, AlarmStatus,
              BalanCurrent, BalanSta+SOC, SOCCapRemain,
              SOCFullCharge, CycleCount, CycleCap, SOH+Precharge,
              RunTime

    All register addresses confirmed against manual pages 8-12.
    """
    BASE = 0x1200

    # ── Block 1: cells + wire res + BatVol + BatWatt ──────────────────────────
    # 0x1200+0x0000 to 0x1200+0x0063 (100 registers = 200 bytes)
    # Register layout (each register = 2 bytes = 1 UINT16):
    #   reg[0..31]   = CellVol0..31  (0x0000..0x003E)
    #   reg[32..33]  = CellSta UINT32 (0x0040)
    #   reg[34]      = CellVolAve    (0x0044)
    #   reg[35]      = CellVdifMax   (0x0046)
    #   reg[36]      = MaxVolCellNbr(hi byte) + MinVolCellNbr(lo byte) (0x0048)
    #   reg[37..68]  = CellWireRes0..31 (0x004A..0x0088)
    #   reg[69]      = TempMos INT16  (0x008A)
    #   reg[70..71]  = CellWireResSta UINT32 (0x008C)
    #   reg[72..73]  = BatVol UINT32  (0x0090)
    #   reg[74..75]  = BatWatt UINT32 (0x0094)
    b1 = read_regs(ser, slave, BASE + 0x0000, 100)

    cells = [b1[i] for i in range(min(nc, 32))]

    tm   = _i16(b1[69]) * 0.1                    # TempMos @ reg 69 (0x008A)
    pv   = _u32(b1[72], b1[73])                  # BatVol  @ reg 72 (0x0090)
    pw   = _u32(b1[74], b1[75])                  # BatWatt @ reg 74 (0x0094)

    # ── Block 2: current + temps + SOC + stats ────────────────────────────────
    # Start at 0x1200+0x0098 (BatCurrent), read 50 registers
    # Register layout (offset from 0x1200+0x0098):
    #   reg[0..1]  = BatCurrent INT32  (0x0098)
    #   reg[2]     = TempBat1 INT16    (0x009C)
    #   reg[3]     = TempBat2 INT16    (0x009E)
    #   reg[4..5]  = AlarmStatus UINT32 (0x00A0)
    #   reg[6]     = BalanCurrent INT16 (0x00A4)
    #   reg[7]     = BalanSta(hi) + SOC(lo) UINT8+UINT8 (0x00A6)
    #   reg[8..9]  = SOCCapRemain INT32 (0x00A8)
    #   reg[10..11]= SOCFullCharge UINT32 (0x00AC)
    #   reg[12..13]= CycleCount UINT32  (0x00B0)
    #   reg[14..15]= CycleCap UINT32    (0x00B4)
    #   reg[16]    = SOH(hi) + Precharge(lo) (0x00B8)
    #   reg[17]    = UserAlarm (0x00BA)
    #   reg[18..19]= RunTime UINT32     (0x00BC)
    b2 = read_regs(ser, slave, BASE + 0x0098, 30)

    pa   = _i32(b2[0], b2[1]) / 1000.0           # BatCurrent mA → A
    tb1  = _i16(b2[2]) * 0.1                     # TempBat1
    tb2  = _i16(b2[3]) * 0.1                     # TempBat2
    soc  = b2[7] & 0xFF                          # SOC low byte of reg[7]
    soh  = (b2[16] >> 8) & 0xFF                  # SOH high byte
    remain = _i32(b2[8], b2[9])                  # SOCCapRemain mAh
    full   = _u32(b2[10], b2[11])                # SOCFullCharge mAh
    cycles = _u32(b2[12], b2[13])                # CycleCount

    # ── Block 3: TempBat3/4 ───────────────────────────────────────────────────
    # 0x1200+0x00F8, count=2
    try:
        b3  = read_regs(ser, slave, BASE + 0x00F8, 2)
        tb3 = _i16(b3[0]) * 0.1
        tb4 = _i16(b3[1]) * 0.1
    except Exception:
        tb3 = tb4 = 0.0

    return {
        "ts":     datetime.now().strftime("%H:%M:%S"),
        "dt":     datetime.now(),
        "pv":     round(pv / 1000, 3),
        "pa":     round(pa, 3),
        "pw":     round(pw / 1000, 2),
        "soc":    soc,
        "soh":    soh,
        "tm":     round(tm,  1),
        "tb1":    round(tb1, 1),
        "tb2":    round(tb2, 1),
        "tb3":    round(tb3, 1),
        "tb4":    round(tb4, 1),
        "remain": remain,
        "full":   full,
        "cycles": cycles,
        "cells":  cells,
    }

def get_ports():
    try: return [p.device for p in serial.tools.list_ports.comports()]
    except: return []

def build_csv(rows):
    if not rows: return ""
    out = []
    for h in rows:
        row = {"Timestamp": h.get("dt", h["ts"]), "Time": h["ts"],
               "Pack_V_V": h["pv"], "Pack_A_A": h["pa"], "Pack_W_W": h["pw"],
               "SOC_%": h["soc"], "SOH_%": h.get("soh", 0),
               "T_MOS_C": h["tm"], "T_Bat1_C": h["tb1"], "T_Bat2_C": h["tb2"],
               "T_Bat3_C": h["tb3"], "T_Bat4_C": h["tb4"],
               "Remain_mAh": h.get("remain", 0), "Full_mAh": h.get("full", 0),
               "Cycles": h.get("cycles", 0)}
        for i, mv in enumerate(h.get("cells", [])):
            row[f"C{i+1}_mV"] = mv
        out.append(row)
    return pd.DataFrame(out).to_csv(index=False)

# ── Charts ────────────────────────────────────────────────────────────────────
def _layout(fig, h=250):
    fig.update_layout(
        paper_bgcolor=TH["app_bg"], plot_bgcolor=TH["plot_bg"],
        margin=dict(l=8, r=8, t=8, b=30), height=h,
        font=dict(color=TH["text_sec"], size=11),
        legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(size=10)),
    )
    fig.update_xaxes(gridcolor=TH["grid"], zeroline=False, showline=False)
    fig.update_yaxes(gridcolor=TH["grid"], zeroline=False, showline=False)
    return fig

METRICS = {
    "Pack Voltage": ("pv",  "#00E5A0", "V"),
    "Pack Current": ("pa",  "#FFB800", "A"),
    "Power":        ("pw",  "#818CF8", "W"),
    "SOC":          ("soc", "#3FB950", "%"),
    "Temp MOS":     ("tm",  "#F87171", "°C"),
    "Temp Bat 1":   ("tb1", "#FB923C", "°C"),
    "Temp Bat 2":   ("tb2", "#FBBF24", "°C"),
    "Temp Bat 3":   ("tb3", "#A78BFA", "°C"),
    "Temp Bat 4":   ("tb4", "#60A5FA", "°C"),
}

def cell_chart(cells):
    if not cells: return go.Figure()
    avg    = np.mean(cells)
    mn_idx = cells.index(min(cells))
    mx_idx = cells.index(max(cells))
    labs   = [f"C{i+1}" for i in range(len(cells))]
    clrs   = ["#F87171" if i==mx_idx else "#60A5FA" if i==mn_idx
              else "#FBBF24" if abs(v-avg)>30 else "#00E5A0"
              for i, v in enumerate(cells)]
    hover  = [f"C{i+1}: {v} mV {'▲ MAX' if i==mx_idx else '▼ MIN' if i==mn_idx else ''}"
              for i, v in enumerate(cells)]
    fig = go.Figure(go.Bar(
        x=labs, y=cells, marker_color=clrs,
        text=cells, textposition="outside",
        textfont=dict(size=8, color=TH["text_sec"]),
        customdata=hover, hovertemplate="%{customdata}<extra></extra>",
    ))
    fig.add_hline(y=avg, line_dash="dot", line_color="#FFB800",
                  annotation_text=f"avg {avg:.0f} mV", annotation_font_size=10)
    for idx, lbl, clr, bg in [
        (mx_idx, "MAX", "#F87171", "rgba(127,29,29,0.8)"),
        (mn_idx, "MIN", "#60A5FA", "rgba(30,58,95,0.8)"),
    ]:
        fig.add_annotation(x=labs[idx], y=cells[idx], text=lbl,
                           showarrow=False, yshift=20,
                           font=dict(color=clr, size=9), bgcolor=bg, borderpad=2)
    _layout(fig, 260)
    fig.update_yaxes(title_text="mV", range=[min(cells)*0.995, max(cells)*1.015])
    return fig

def trend_chart(history, name):
    if not history: return go.Figure()
    key, clr, unit = METRICS[name]
    ts   = [h["ts"] for h in history]
    vals = [h[key]  for h in history]
    r, g, b = int(clr[1:3],16), int(clr[3:5],16), int(clr[5:7],16)
    fig = go.Figure(go.Scatter(
        x=ts, y=vals, mode="lines",
        fill="tozeroy", fillcolor=f"rgba({r},{g},{b},0.11)",
        line=dict(color=clr, width=2.2),
        hovertemplate=f"{name}: %{{y:.3f}} {unit}<br>%{{x}}<extra></extra>",
    ))
    fig.update_xaxes(tickangle=-25, nticks=8)
    fig.update_yaxes(title_text=unit)
    return _layout(fig, 250)

def temp_chart(history):
    if not history: return go.Figure()
    fig = go.Figure()
    ts   = [h["ts"] for h in history]
    keys = [("MOS","tm"),("Bat1","tb1"),("Bat2","tb2"),("Bat3","tb3"),("Bat4","tb4")]
    last = history[-1]
    tv   = [last[k] for _, k in keys]
    mx_i = tv.index(max(tv))
    mn_i = tv.index(min(tv)) if max(tv) != min(tv) else -1
    clrs = ["#FB923C","#FBBF24","#A78BFA","#9CA3AF","#6B7280"]
    for i, (name, key) in enumerate(keys):
        clr = "#F87171" if i==mx_i else "#60A5FA" if i==mn_i else clrs[i]
        w   = 3.0 if i in (mx_i, mn_i) else 1.6
        lbl = f"{name} {'▲' if i==mx_i else '▼' if i==mn_i else ''}"
        fig.add_trace(go.Scatter(
            x=ts, y=[h[key] for h in history], mode="lines", name=lbl,
            line=dict(color=clr, width=w),
            hovertemplate=f"{name}: %{{y:.1f}} °C<extra></extra>",
        ))
        if i in (mx_i, mn_i):
            vals = [h[key] for h in history]
            fig.add_trace(go.Scatter(
                x=[ts[-1]], y=[vals[-1]], mode="markers", showlegend=False,
                marker=dict(color=clr, size=9, line=dict(color="white", width=1.5)),
            ))
    fig.update_xaxes(tickangle=-25, nticks=8)
    fig.update_yaxes(title_text="°C")
    fig.update_layout(legend=dict(
        orientation="h", yanchor="bottom", y=1.01, xanchor="left", x=0, font=dict(size=10)))
    return _layout(fig, 270)

# ── SIDEBAR ───────────────────────────────────────────────────────────────────
with st.sidebar:
    night = st.session_state.night_mode
    if st.button("☀ Day Mode" if night else "🌙 Night Mode",
                 key="theme", use_container_width=True):
        st.session_state.night_mode = not night
        st.rerun()

    st.divider()
    st.markdown("## 🔋 Max_Trace Pro")
    st.caption("极空 RS485 Modbus V1.1")
    st.divider()

    st.markdown("**Connection**")
    detected     = get_ports()
    port_default = detected[0] if detected else "/dev/ttyUSB0"
    st.caption(f"Detected: {', '.join(detected)}" if detected else "No ports detected")
    port     = st.text_input("COM Port", port_default)
    baud     = st.selectbox("Baud Rate", [9600,19200,38400,57600,115200], index=4)
    parity   = st.selectbox("Parity", ["None (N)","Even (E)","Odd (O)"], index=0)
    par      = {"None (N)":"N","Even (E)":"E","Odd (O)":"O"}[parity]
    stopbits = st.selectbox("Stop Bits", [1,2], index=0)
    slave    = st.number_input("Slave Address", 1, 247, 1)

    st.divider()
    st.markdown("**Acquisition**")
    nc      = st.slider("Cell Count", 1, 32, st.session_state.ncells,
                        help="Set to your actual cell count (e.g. 16, 20, 24)")
    poll_ms = st.slider("Poll Interval (ms)", 500, 5000, 1500, step=100,
                        help="3 Modbus reads per cycle — allow ≥500ms")
    max_pts = st.slider("Max History Points", 100, 1000, 300, step=50)
    st.session_state.ncells = nc

    st.divider()
    ca, cb = st.columns(2)
    with ca:
        if st.button("▶ Connect", key="s_start", type="primary",
                     use_container_width=True, disabled=st.session_state.running):
            try:
                if st.session_state.ser:
                    try: st.session_state.ser.close()
                    except: pass
                s = serial.Serial(port=port, baudrate=baud, bytesize=8,
                                  parity=par, stopbits=stopbits, timeout=2)
                st.session_state.ser         = s
                st.session_state.running     = True
                st.session_state.conn_error  = ""
                st.session_state.read_errors = 0
                st.session_state.last_error  = ""
            except Exception as e:
                st.session_state.conn_error = str(e)
            st.rerun()
    with cb:
        if st.button("⏹ Disconnect", key="s_stop", type="secondary",
                     use_container_width=True, disabled=not st.session_state.running):
            st.session_state.running   = False
            st.session_state.recording = False
            if st.session_state.ser:
                try: st.session_state.ser.close()
                except: pass
                st.session_state.ser = None
            st.rerun()

    if st.session_state.conn_error:
        st.markdown(f'<div class="err-box"><strong>Connection failed</strong><br>'
                    f'{st.session_state.conn_error}</div>', unsafe_allow_html=True)

    st.markdown("")
    rec = st.session_state.recording
    if st.button("⏹ Stop Recording" if rec else "⏺ Start Recording", key="rec_btn",
                 type="primary" if rec else "secondary",
                 use_container_width=True, disabled=not st.session_state.running):
        if rec: st.session_state.recording = False
        else:
            st.session_state.recorded  = []
            st.session_state.recording = True
        st.rerun()

    if not rec and st.session_state.recorded:
        n = len(st.session_state.recorded)
        st.success(f"Recorded {n} samples")
        st.download_button(f"⬇ Download Recording ({n} rows)",
                           data=build_csv(st.session_state.recorded),
                           file_name=f"bms_rec_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                           mime="text/csv", use_container_width=True, key="dl_rec")

    if st.session_state.running:
        errs = st.session_state.read_errors
        st.markdown(f'<div class="conn-box"><span style="color:#3FB950;font-weight:700;">'
                    f'CONNECTED{" · ⏺ REC" if rec else ""}{f" · {errs} err" if errs else ""}'
                    f'</span><br><span style="color:#6B7280;">{port} · {baud} bps · '
                    f'8{par[0]}{stopbits} · Slave {slave}</span></div>', unsafe_allow_html=True)
        if st.session_state.last_error:
            st.warning(f"Last error: {st.session_state.last_error}")
    else:
        st.markdown('<div class="conn-box"><span style="color:#F85149;font-weight:700;">'
                    'DISCONNECTED</span><br><span style="color:#6B7280;">'
                    'Configure port and click Connect</span></div>', unsafe_allow_html=True)

    st.divider()
    if st.button("🗑 Clear History", use_container_width=True, key="clr"):
        st.session_state.history     = []
        st.session_state.read_errors = 0
        st.session_state.last_error  = ""
        st.rerun()

    if st.session_state.history:
        st.download_button("⬇ Download All History",
                           data=build_csv(st.session_state.history),
                           file_name=f"bms_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                           mime="text/csv", use_container_width=True, key="dl_all")
# ── AUTO REFRESH (SMOOTH, NO FLICKER) ───────────────────────────────────────


if st.session_state.running:
    st_autorefresh(interval=poll_ms, key="bms_refresh")


# ── BACKGROUND THREAD (DATA ONLY) ────────────────────────────────────────────
import threading

def reader_loop():
    while st.session_state.running:
        try:
            ser = st.session_state.ser
            if not ser:
                break

            sample = read_bms(ser, slave, nc)

            st.session_state.read_errors = 0
            st.session_state.last_error = ""

            st.session_state.history.append(sample)

            if len(st.session_state.history) > max_pts:
                st.session_state.history.pop(0)

            if st.session_state.recording:
                st.session_state.recorded.append(sample)

        except Exception as ex:
            st.session_state.read_errors += 1
            st.session_state.last_error = str(ex)

            if st.session_state.read_errors >= 10:
                st.session_state.running = False
                try: ser.close()
                except: pass
                st.session_state.ser = None
                st.session_state.conn_error = f"Auto-disconnected: {ex}"
                break

        time.sleep(poll_ms / 1000)


# ── START THREAD ─────────────────────────────────────────────────────────────
if st.session_state.running and st.session_state.ser:
    if not st.session_state.get("thread_running", False):
        t = threading.Thread(target=reader_loop, daemon=True)
        t.start()
        st.session_state.thread_running = True


# ── RESET THREAD ON STOP ─────────────────────────────────────────────────────
if not st.session_state.running:
    st.session_state.thread_running = False


# ── DASHBOARD RENDER (NO LOOP, CLEAN) ─────────────────────────────────────────
history = st.session_state.history
d = history[-1] if history else None


# Header
if st.session_state.running:
    badge = '<div class="bdg-live"><span class="bdot"></span>LIVE</div>'
elif st.session_state.conn_error:
    badge = '<div class="bdg-stop">ERROR</div>'
else:
    badge = '<div class="bdg-stop">DISCONNECTED</div>'

st.markdown(f"""<div class="hdr">
  <div>
    <div class="hdr-title">Maxvolt Energy: BMS Live Monitor</div>
  </div>
  <div>{badge}</div>
</div>""", unsafe_allow_html=True)


# Stop if no data
if not history:
    st.info("System Standby. Click Connect.")
    st.stop()


# ── KPI Cards ────────────────────────────────────────────────────────────────
soc_c = "#3FB950" if d["soc"]>30 else ("#D29922" if d["soc"]>15 else "#F85149")
cur_c = "#60A5FA" if d["pa"]>=0 else "#FB923C"
cur_l = "Charging" if d["pa"]>=0 else "Discharging"

st.markdown(f"""<div class="kpi-row">
  <div class="kpi">
    <div class="kpi-bar" style="background:#00E5A0"></div>
    <div class="kpi-lbl">Pack Voltage</div>
    <span class="kpi-val">{d['pv']:.3f}</span><span class="kpi-unit">V</span>
  </div>
  <div class="kpi">
    <div class="kpi-bar" style="background:{cur_c}"></div>
    <div class="kpi-lbl">Pack Current</div>
    <span class="kpi-val" style="color:{cur_c};">{d['pa']:+.3f}</span>
    <span class="kpi-unit">A</span>
    <div class="kpi-hint">{cur_l}</div>
  </div>
  <div class="kpi">
    <div class="kpi-bar" style="background:#818CF8"></div>
    <div class="kpi-lbl">Power</div>
    <span class="kpi-val">{d['pw']:.2f}</span><span class="kpi-unit">W</span>
  </div>
  <div class="kpi">
    <div class="kpi-bar" style="background:{soc_c}"></div>
    <div class="kpi-lbl">SOC</div>
    <span class="kpi-val">{d['soc']}</span><span class="kpi-unit">%</span>
  </div>
</div>""", unsafe_allow_html=True)


# ── Charts ───────────────────────────────────────────────────────────────────
st.markdown('<span class="sec">Cell Voltages</span>', unsafe_allow_html=True)
st.plotly_chart(cell_chart(d.get("cells", [])), use_container_width=True)

st.markdown('<span class="sec">Trend</span>', unsafe_allow_html=True)
st.plotly_chart(trend_chart(history, st.session_state.sel), use_container_width=True)

st.markdown('<span class="sec">Temperature Overview</span>', unsafe_allow_html=True)
st.plotly_chart(temp_chart(history), use_container_width=True)


# ── Table ────────────────────────────────────────────────────────────────────
st.markdown('<span class="sec">Recent Readings</span>', unsafe_allow_html=True)
rows = []
for h in reversed(history[-20:]):
    rows.append({
        "Time": h["ts"],
        "Voltage": h["pv"],
        "Current": h["pa"],
        "SOC": h["soc"]
    })

st.dataframe(pd.DataFrame(rows), use_container_width=True)