"""
dashboard.py - staff dashboard for EcoWatch Desa Mentari.

Run (second terminal, same folder):   streamlit run dashboard.py

Tabs:
  1. Live camera       - real-time camera view + camera data + Stop button
  2. Alerts & Review   - replay recordings, approve/reject "AI unsure" alerts, record the action taken
  3. Reports           - full report, weekly report, monthly report (download as HTML / CSV)
"""
import base64
import html
import time
from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st

import store

st.set_page_config(page_title="EcoWatch Desa Mentari", page_icon="♻️", layout="wide")

ACTION_TYPES = [
    "Warning notice issued",
    "Compound / fine issued (penalty)",
    "Referred to MBPJ / authorities",
    "Waste cleared by cleaning crew",
    "Extra patrol / signage / CCTV added",
    "No action needed",
    "Other",
]
OPEN_STATUSES = ["Reported", "Confirmed"]            # real dumping, waiting for action
VALID_STATUSES = ["Reported", "Confirmed", "Action taken", "Closed"]


# ------------------------------------------------------------------ helpers
def fit(fn, *args, **kwargs):
    """Make a widget fill the page width on both old and new Streamlit versions."""
    for extra in ({"width": "stretch"}, {"use_container_width": True}):
        try:
            return fn(*args, **kwargs, **extra)
        except Exception:
            continue
    return fn(*args, **kwargs)


def load_df():
    rows = None
    for _ in range(3):
        try:
            rows = store.read_rows()
            break
        except OSError:
            time.sleep(0.2)
    df = pd.DataFrame(rows or [], columns=store.COLUMNS)
    for c in ("timestamp", "review_time", "action_time"):
        df[c] = pd.to_datetime(df[c], errors="coerce")
    df["count"] = pd.to_numeric(df["count"], errors="coerce").fillna(0).astype(int)
    df["penalty_amount"] = pd.to_numeric(df["penalty_amount"], errors="coerce")
    return df


def fmt_dur(seconds):
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


def flash(msg):
    st.session_state["flash"] = msg


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ------------------------------------------------------------------ header
st.title("♻️ EcoWatch Desa Mentari: Dumping Monitor")
st.caption("Prototype dashboard for JMB/MC staff: live camera, alert review, action records and reports.")
st.sidebar.header("Staff")
st.sidebar.text_input("Your name", key="staff", placeholder="e.g. Ahmad (JMB)")
st.sidebar.caption("Used as the default name when you approve alerts or record actions.")
if st.sidebar.button("🔄 Refresh data"):
    st.rerun()


@st.fragment(run_every=3)
def alert_banner():
    df = load_df()
    n = len(df)
    prev = st.session_state.get("seen_n")
    if prev is not None and n > prev:
        st.toast(f"🚨 New alert: {df.iloc[-1]['alert_id']} ({df.iloc[-1]['items']})")
    st.session_state["seen_n"] = n
    pending = int((df["status"] == "Pending review").sum())
    awaiting = int(df["status"].isin(OPEN_STATUSES).sum())
    if pending:
        st.warning(f"⚠️ **{pending} alert(s) need manual review** (the AI was unsure). "
                   "Open the *Alerts & Review* tab and press Refresh if you do not see them.")
    if awaiting:
        st.info(f"📌 {awaiting} confirmed incident(s) are waiting for an action to be recorded.")


alert_banner()
tab_live, tab_alerts, tab_reports = st.tabs(["🔴 Live camera", "🚨 Alerts & Review", "📊 Reports"])


# ------------------------------------------------------------------ tab 1: live camera
with tab_live:
    @st.fragment(run_every=1)
    def live_view():
        status = store.read_json(store.STATUS_JSON)
        age = time.time() - status.get("heartbeat", 0) if status else 1e9
        online = bool(status) and status.get("state") == "ONLINE" and age < 5
        big = st.toggle("Large view (camera uses the full page width)", value=True, key="live_big")

        def show_picture():
            data = None
            if store.LIVE_JPG.exists():
                try:
                    data = store.LIVE_JPG.read_bytes()
                except OSError:
                    data = None
            if data:
                fit(st.image, data, caption="LIVE" if online else "Last frame (camera is offline)")
            else:
                st.info("No camera feed yet. Start the camera in another terminal:  `python detector.py`")

        def camera_data():
            st.markdown("### 🟢 Camera ONLINE" if online else "### 🔴 Camera OFFLINE")
            if status:
                lines = [("Location", status.get("location", "-")),
                         ("Started", status.get("started_at", "-")),
                         ("Resolution", status.get("resolution", "-"))]
                if online:
                    lines += [
                        ("Mode", "Learning baseline..." if status.get("learning_baseline") else "Monitoring"),
                        ("Uptime", fmt_dur(status.get("uptime_s", 0))),
                        ("FPS", status.get("fps", "-")),
                        ("People in view", status.get("persons", 0)),
                        ("Objects in zone", status.get("objects_in_zone", 0)),
                        ("Flagged items", status.get("flagged_items", 0)),
                        ("Recording", "🔴 REC" if status.get("recording") else "idle"),
                    ]
                lines += [("Alerts this session", status.get("alerts_this_session", 0)),
                          ("Last alert", f'{status.get("last_alert_id") or "-"} {status.get("last_alert_time", "")}')]
                st.markdown("\n".join(f"**{k}:** {v}  " for k, v in lines))
            if st.button("⏹ Stop camera", disabled=not online, key="stop_cam"):
                store.send_command("stop")
                st.toast("Stop command sent. The camera will close in a moment.")
            st.caption("The camera keeps running and detecting until you stop it here or press **q** in the camera window.")

        if big:
            show_picture()
            camera_data()
        else:
            left, right = st.columns([3, 1])
            with left:
                show_picture()
            with right:
                camera_data()

    live_view()


# ------------------------------------------------------------------ tab 2: alerts, review, action
with tab_alerts:
    msg = st.session_state.pop("flash", None)
    if msg:
        st.success(msg)
    df = load_df()
    if df.empty:
        st.info("No alerts yet. Run `detector.py` and leave an object behind in the zone.")
    else:
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Total alerts", len(df))
        m2.metric("⚠️ Pending review", int((df.status == "Pending review").sum()))
        m3.metric("📌 Awaiting action", int(df.status.isin(OPEN_STATUSES).sum()))
        m4.metric("✅ Action taken / closed", int(df.status.isin(["Action taken", "Closed"]).sum()))
        m5.metric("❌ Rejected", int((df.status == "Rejected").sum()))

        all_status = ["Pending review", "Confirmed", "Reported", "Action taken", "Closed", "Rejected"]
        chosen = st.multiselect("Show alerts with status", all_status, default=all_status)
        view = df[df.status.isin(chosen)].sort_values("timestamp", ascending=False)
        cols = ["alert_id", "timestamp", "location", "items", "count", "severity",
                "certainty", "status", "action_type"]
        fit(st.dataframe, view[cols], hide_index=True)

        if view.empty:
            st.info("No alerts match this filter.")
        else:
            st.divider()
            ids = view["alert_id"].tolist()
            sel = st.selectbox(
                "Select an alert to open", ids,
                format_func=lambda i: "{} | {} | {} | {}".format(
                    i, view.loc[view.alert_id == i, "timestamp"].iloc[0], 
                    view.loc[view.alert_id == i, "items"].iloc[0],
                    view.loc[view.alert_id == i, "status"].iloc[0]))
            row = df[df.alert_id == sel].iloc[0]
            staff = st.session_state.get("staff", "")

            left, right = st.columns(2)
            with left:
                snap = store.ALERT_DIR / str(row["snapshot"])
                if row["snapshot"] and snap.exists():
                    fit(st.image, str(snap), caption=f"Evidence photo for {sel}")
                clip = store.CLIP_DIR / str(row["video"]) if row["video"] else None
                if clip is not None and clip.exists():
                    if st.button("▶ Replay detection recording", key=f"replay_{sel}"):
                        st.session_state["replay_id"] = sel
                    if st.session_state.get("replay_id") == sel:
                        data = clip.read_bytes()
                        st.video(data)
                        st.caption("Video will not play? Run `pip install -r requirements.txt`, then "
                                   "`python fix_clips.py` (fixes old recordings), and replay again.")
                        st.download_button("⬇ Download recording", data, file_name=clip.name,
                                           mime="video/mp4", key=f"dl_{sel}")
                else:
                    st.caption("🎞 Recording is not available yet (it is saved a few seconds after the alert).")
            with right:
                st.subheader(f"{sel}  ·  {row['status']}")
                st.markdown(
                    f"**Time:** {row['timestamp']}  \n**Location:** {row['location']}  \n"
                    f"**Items:** {row['items']}  \n**Severity:** {row['severity']}  \n"
                    f"**AI certainty:** {row['certainty']}" + (f" ({row['reason']})" if row["reason"] else ""))
                if row["reviewed_by"]:
                    st.markdown(f"**Reviewed by:** {row['reviewed_by']} at {row['review_time']}  \n"
                                f"**Review note:** {row['review_note'] or '-'}")
                if row["action_type"]:
                    pen = f" · RM {row['penalty_amount']:.2f}" if pd.notna(row["penalty_amount"]) and row["penalty_amount"] > 0 else ""
                    st.markdown(f"**Action:** {row['action_type']}{pen}  \n"
                                f"**By:** {row['action_by'] or '-'} at {row['action_time']}  \n"
                                f"**Details:** {row['action_note'] or '-'}")

                # ---- manual approval for AI-unsure alerts ----
                if row["status"] == "Pending review":
                    st.warning("The AI was **unsure** about this alert"
                               + (f": {row['reason']}." if row["reason"] else ".")
                               + " Watch the recording, then decide.")
                    reviewer = st.text_input("Reviewer name", value=staff, key=f"rev_{sel}")
                    note = st.text_area("Review note (optional)", key=f"note_{sel}")
                    b1, b2 = st.columns(2)
                    if b1.button("✅ Confirm: illegal dumping", key=f"confirm_{sel}", type="primary"):
                        store.update_alert(sel, status="Confirmed", reviewed_by=reviewer,
                                           review_time=now_str(), review_note=note)
                        flash(f"{sel} confirmed as illegal dumping. You can now record the action taken.")
                        st.rerun()
                    if b2.button("❌ Reject: not illegal dumping", key=f"reject_{sel}"):
                        store.update_alert(sel, status="Rejected", reviewed_by=reviewer,
                                           review_time=now_str(), review_note=note)
                        flash(f"{sel} rejected (not illegal dumping).")
                        st.rerun()

            # ---- action record ----
            if row["status"] in VALID_STATUSES:
                st.divider()
                st.subheader("📝 Record action taken")
                with st.form(f"action_form_{sel}"):
                    idx = ACTION_TYPES.index(row["action_type"]) if row["action_type"] in ACTION_TYPES else 0
                    a_type = st.selectbox("Action taken", ACTION_TYPES, index=idx)
                    officer = st.text_input("Officer / staff name", value=row["action_by"] or staff)
                    c1, c2 = st.columns(2)
                    amount = c1.number_input(
                        "Penalty amount (RM), if any", min_value=0.0, step=10.0,
                        value=float(row["penalty_amount"]) if pd.notna(row["penalty_amount"]) else 0.0)
                    ref = c2.text_input("Notice / compound reference no.", value=row["penalty_ref"])
                    note = st.text_area("Details of the action / outcome", value=row["action_note"])
                    close = st.checkbox("Close this case (completed / waste cleared)",
                                        value=(row["status"] == "Closed"))
                    submitted = st.form_submit_button("💾 Submit action")
                if submitted:
                    store.update_alert(sel, action_type=a_type, action_by=officer, action_note=note,
                                       action_time=now_str(), penalty_amount=amount if amount > 0 else "",
                                       penalty_ref=ref, status="Closed" if close else "Action taken")
                    flash(f"Action saved for {sel}.")
                    st.rerun()
            elif row["status"] == "Pending review":
                st.caption("Review the alert above first. Actions can be recorded after it is confirmed.")


# ------------------------------------------------------------------ tab 3: reports
def bar_table(series, color="#2e7d32"):
    if series.empty:
        return "<p class='muted'>No data</p>"
    mx = max(series.max(), 1)
    rows = "".join(
        f"<tr><td>{html.escape(str(k))}</td><td class='bar'><div style='width:{max(3, int(100 * v / mx))}%;"
        f"background:{color}'></div></td><td>{int(v)}</td></tr>" for k, v in series.items())
    return f"<table class='bars'>{rows}</table>"


def build_report(d, title, period, include_photos):
    valid = d[d.status.isin(VALID_STATUSES)]
    rejected = d[d.status == "Rejected"]
    pending = d[d.status == "Pending review"]
    actioned = d[d.action_time.notna()]
    pen = d[d.penalty_amount.fillna(0) > 0]
    unsure = d[d.certainty == "Unsure"]
    resp = (actioned.action_time - actioned.timestamp).dt.total_seconds().div(3600)
    avg_resp = f"{resp.mean():.1f} h" if len(resp) else "-"
    kpis = [("Total alerts", len(d)), ("Confirmed incidents", len(valid)),
            ("Rejected (not dumping)", len(rejected)), ("Pending review", len(pending)),
            ("Actions recorded", len(actioned)), ("Penalties issued", len(pen)),
            ("Penalty total (RM)", f"{pen.penalty_amount.sum():.2f}"), ("Avg. time to action", avg_resp)]
    cards = "".join(f"<div class='card'><div class='v'>{v}</div><div class='k'>{k}</div></div>" for k, v in kpis)
    by_day = d.groupby(d.timestamp.dt.strftime("%Y-%m-%d")).size()
    by_hour = d.groupby(d.timestamp.dt.hour).size()
    by_hour.index = [f"{h:02d}:00" for h in by_hour.index]
    unsure_ok = int(unsure.status.isin(VALID_STATUSES).sum())
    unsure_no = int((unsure.status == "Rejected").sum())
    table = d.sort_values("timestamp")[["alert_id", "timestamp", "location", "items", "severity",
                                        "certainty", "status", "action_type", "penalty_amount"]].fillna("")
    photos = ""
    if include_photos:
        for _, r in valid.head(30).iterrows():
            p = store.ALERT_DIR / str(r["snapshot"])
            if r["snapshot"] and p.exists():
                b64 = base64.b64encode(p.read_bytes()).decode()
                photos += (f"<figure><img src='data:image/jpeg;base64,{b64}'/>"
                           f"<figcaption>{html.escape(r['alert_id'])} · {html.escape(str(r['timestamp']))} · "
                           f"{html.escape(r['items'])}</figcaption></figure>")
        photos = f"<h2>Evidence photos</h2><div class='photos'>{photos}</div>" if photos else ""
    css = ("body{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#1b1b1b}"
           "h1{color:#1b5e20;margin-bottom:0}h2{color:#1b5e20;border-bottom:2px solid #c8e6c9;padding-bottom:4px;margin-top:28px}"
           ".muted{color:#666}.cards{display:flex;flex-wrap:wrap;gap:10px}"
           ".card{background:#e8f5e9;border-radius:8px;padding:10px 16px;min-width:130px}"
           ".card .v{font-size:24px;font-weight:700;color:#1b5e20}.card .k{font-size:12px;color:#444}"
           "table{border-collapse:collapse;width:100%;font-size:13px}th,td{border:1px solid #ddd;padding:5px 8px;text-align:left}"
           "th{background:#f1f8e9}table.bars td{border:none;padding:3px 8px}table.bars td.bar{width:55%}"
           "table.bars div{height:14px;border-radius:3px}.photos{display:flex;flex-wrap:wrap;gap:12px}"
           "figure{margin:0;width:300px}figure img{width:100%;border-radius:6px}figcaption{font-size:12px;color:#444}"
           ".two{display:grid;grid-template-columns:1fr 1fr;gap:24px}")
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title>
<style>{css}</style></head><body>
<h1>♻️ {html.escape(title)}</h1>
<p class='muted'>Period: {html.escape(period)} · Generated: {now_str()} · EcoWatch Desa Mentari (prototype)</p>
<h2>Summary</h2><div class='cards'>{cards}</div>
<p class='muted'>Confirmed incidents = alerts the AI was confident about, or that staff approved. Alerts the AI was unsure about:
{len(unsure)} total, {unsure_ok} approved by staff, {unsure_no} rejected, {len(unsure) - unsure_ok - unsure_no} still pending.</p>
<div class='two'><div><h2>Alerts by location</h2>{bar_table(d.groupby('location').size().sort_values(ascending=False))}
<h2>Alerts by severity</h2>{bar_table(d.groupby('severity').size(), '#ef6c00')}</div>
<div><h2>Alerts by day</h2>{bar_table(by_day, '#1565c0')}
<h2>Alerts by hour of day</h2>{bar_table(by_hour, '#6a1b9a')}</div></div>
<h2>Actions taken</h2>{bar_table(d[d.action_type != ''].groupby('action_type').size(), '#00838f')}
<h2>Incident list</h2>{table.to_html(index=False, border=0)}
{photos}</body></html>"""


with tab_reports:
    df = load_df()
    st.subheader("Generate a report")
    if df.empty:
        st.info("No alerts recorded yet, so there is nothing to report.")
    else:
        kind = st.radio("Report type", ["Full report", "Weekly report", "Monthly report"], horizontal=True)
        today = date.today()
        if kind == "Weekly report":
            d0 = st.date_input("Pick any date in the week you want", value=today, key="wk")
            start = d0 - timedelta(days=d0.weekday())
            end = start + timedelta(days=6)
        elif kind == "Monthly report":
            d0 = st.date_input("Pick any date in the month you want", value=today, key="mo")
            start = d0.replace(day=1)
            end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        else:
            start, end = df["timestamp"].min().date(), max(df["timestamp"].max().date(), today)
        st.caption(f"Period: **{start} to {end}**")
        photos = st.checkbox("Include evidence photos in the downloadable report", value=False)
        if st.button("📄 Generate report", type="primary"):
            sub = df[(df.timestamp.dt.date >= start) & (df.timestamp.dt.date <= end)]
            if sub.empty:
                st.session_state["report"] = None
                st.warning("There are no alerts in this period.")
            else:
                title = {"Full report": "Illegal Dumping Full Report",
                         "Weekly report": "Illegal Dumping Weekly Report",
                         "Monthly report": "Illegal Dumping Monthly Report"}[kind]
                st.session_state["report"] = {
                    "html": build_report(sub, title, f"{start} to {end}", photos),
                    "csv": sub.to_csv(index=False).encode("utf-8-sig"),
                    "name": f"{kind.split()[0].lower()}_report_{start}_{end}"}
        rep = st.session_state.get("report")
        if rep:
            d1, d2, _ = st.columns([1, 1, 3])
            d1.download_button("⬇ Download report (HTML)", rep["html"], file_name=rep["name"] + ".html",
                               mime="text/html")
            d2.download_button("⬇ Download data (CSV)", rep["csv"], file_name=rep["name"] + ".csv",
                               mime="text/csv")
            st.caption("Tip: open the HTML file in your browser and choose Print, Save as PDF.")
            if hasattr(st, "iframe"):                       # newer Streamlit
                st.iframe(rep["html"], height=900)
            else:                                           # older Streamlit
                import streamlit.components.v1 as components
                components.html(rep["html"], height=900, scrolling=True)
