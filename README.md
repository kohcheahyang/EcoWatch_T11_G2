# EcoWatch Desa Mentari

**AI illegal-dumping detection prototype** for the EcoWatch / Clean Environment Monitoring project (Theme 4).

A camera watches a chosen area. When someone leaves an object behind, EcoWatch raises an alert, saves a photo and a short
recording, and sends it to a staff dashboard where it can be reviewed, acted on and reported.

```
Camera -> YOLOv8 AI (finds people and objects) -> dumping rules (monitor.py)
       -> alert + snapshot + recording (alerts/ folder)
       -> staff dashboard: Live camera | Alerts & Review | Reports
```

---

## Table of contents
1. [Setup (do this once)](#1-setup-do-this-once)
2. [Run the system](#2-run-the-system)
3. [Using the camera window](#3-using-the-camera-window)
4. [Using the dashboard](#4-using-the-dashboard)
5. [How the AI decides](#5-how-the-ai-decides)
6. [Project files](#6-project-files)
7. [Limitations and privacy](#7-limitations-and-privacy)

---


## 1. Setup (do this once)
Needs Python 3.9+.

### Step 1: Create a virtual environment

**Windows**
```
python -m venv venv
venv\Scripts\activate
```

**macOS / Linux**
```
python3 -m venv venv
source venv/bin/activate
```

When it works, the line starts with **`(venv)`**.

### Step 2: Install the packages
```
pip install -r requirements.txt
```
This takes several minutes. Wait until you see `Successfully installed ...`.

### Step 3: Check that it works
```
python test_monitor.py
```
You should see: `All 8 scenarios passed.`

Setup is finished. You never need to repeat Steps 1 to 4 on this computer.

> **Using another computer?** Repeat the setup there. Do **not** copy the `venv` folder between computers, because it will not work.

---

## 2. Run the system

You need **two terminal windows**, both opened in the project folder, and **both with the virtual environment activated**
(`venv\Scripts\activate` on Windows, `source venv/bin/activate` on macOS/Linux).

### Terminal 1: the camera and AI
```
python detector.py
```
1. The first time, it downloads the AI model (about 6 MB). Wait for it.
2. A window opens showing the camera. **Drag a box with the mouse** over the area you want to watch (for example the floor
   in front of the camera), then press **Enter**. Press **Esc** instead to watch the whole picture.
3. **Stay out of the picture for about 4 seconds.** The bottom of the screen says `LEARNING BASELINE...`. During this time
   the system learns what is normally there (bins, furniture) so it will not flag them.
4. When it says `MONITORING`, the system is live.

The camera keeps running until you quit (press **q** in the camera window, or press **Stop camera** in the dashboard).

### Terminal 2: the dashboard
```
streamlit run dashboard.py
```
Your browser opens automatically. If it does not, open **http://localhost:8501**.

You can start the dashboard before or after the camera. It updates by itself.

---

## 3. Using the camera window

| Key | What it does |
|---|---|
| `q` | Quit and stop the camera |
| `f` | Fullscreen on / off |
| `r` | Redraw the monitoring zone |
| `b` | Forget everything and re-learn the background |

The window can also be resized by dragging its edges or pressing the maximise button.

**What the colours mean**

| Colour on screen          | Meaning                                                        |
|---------------------------|----------------------------------------------------------------|
| Yellow rectangle          | The monitored zone                                             |
| Green box                 | A person                                                       |
| Grey box                  | A background object (ignored)                                  |
| White box                 | An object with a person still next to it                       |
| Orange box with a timer (e.g. `bottle 3/8s`) | A stationary object counting up to an alert |
| **Red** box and banner    | **Dumping detected.** The AI is confident                      |
| **Purple** box and banner | **AI unsure.** Sent to staff for manual review                 |
| Red `REC` dot             | A recording is being saved                                     |

---

## 4. Using the dashboard

Enter your name in the left sidebar. It is used as the default name when you review alerts or record actions.

### Tab 1: Live camera
- Live picture from the camera, with the camera data beside or below it: online/offline, mode, uptime, FPS, people in view,
  objects in zone, flagged items, recording status, alerts this session.
- **Large view** switch: full-width picture (default) or side-by-side layout.
- **Stop camera** button: shuts the camera down safely from the dashboard.

### Tab 2: Alerts & Review
1. The top row shows counts: total, pending review, awaiting action, action taken/closed, rejected.
2. Filter the list by status, then pick an alert from the dropdown.
3. You can see the evidence photo and the alert details.
4. **▶ Replay detection recording** plays the video (15 seconds before and 5 seconds after the alert). The recording appears
   a few seconds after the alert. You can also download it.
5. **AI-unsure alerts (status `Pending review`):** watch the recording, then press
   **✅ Confirm: illegal dumping** or **❌ Reject: not illegal dumping**. You can add a note.
6. **Record action taken** (for confirmed alerts): choose the action (warning, fine/compound, referred to MBPJ, waste cleared,
   extra patrol, no action, other), enter the penalty amount and notice number if any, add details, and press **Submit action**.
   Tick *Close this case* when everything is finished.
7. **🗑 Delete alerts** (at the bottom): remove test or demo alerts together with their photos and recordings.
   Use **Reject** instead of Delete for real incidents, so a record is kept.

**Status flow**
```
AI confident:  Reported ------------------------> Action taken -> Closed
AI unsure:     Pending review -> Confirmed ------> Action taken -> Closed
                              -> Rejected (not dumping)
```

### Tab 3: Reports
1. Choose **Full report**, **Weekly report** or **Monthly report** (for weekly and monthly, pick any date inside the period).
2. Optionally tick *Include evidence photos*.
3. Press **Generate report**.
4. Download as **HTML** (open it in a browser and use Print, Save as PDF) or **CSV** (opens in Excel).

The report shows totals, confirmed incidents, rejected alerts, penalties, average time to action, alerts by location, severity,
day and hour, actions taken, results of the AI-unsure reviews, and the full incident list.

---

## 5. How the AI decides

An object is flagged as dumping only if **all** of these are true:
1. It is inside the monitored zone.
2. It appeared while a person was next to it.
3. The person has left (nobody near it for `--gone` seconds).
4. It has not moved for `--stationary` seconds.

Objects already present during the warm-up are the **baseline** and are ignored.

**When the AI is "unsure"** (alert goes to staff for manual approval):
- an object appeared or moved but **nobody was seen placing it**, or
- the AI's **average confidence** for the object is below `--unsure-conf`.

**Severity** depends on how many items were dumped: 1 = Low, 2 to 3 = Medium, 4 or more = High.

---

## 6. Project files

| File               | Purpose                                                   |
|--------------------|-----------------------------------------------------------|
| `detector.py`      | Runs the camera and AI. Run this first.                   |
| `dashboard.py`     | Staff dashboard. Run with `streamlit run dashboard.py`.   |
| `monitor.py`       | The dumping and "unsure" decision logic.                  |
| `store.py`         | Shared storage used by both programs.                     |
| `requirements.txt` | List of packages to install.                              |
| `test_monitor.py`  | Tests the logic without a camera.                         |
| `fix_clips.py`     | Repairs old recordings that will not play in the browser. |
| `README.md`        | This file.                                                |

**Created automatically in the `alerts/` folder**

| File                           | Purpose                                                      |
|--------------------------------|--------------------------------------------------------------|
| `alerts.csv`                   | One row per alert, including review and action records       |
| `snapshot_*.jpg`               | Evidence photo for each alert                                |
| `clips/A0001.mp4`              | Recording for each alert                                     |
| `live.jpg`, `live_status.json` | Live camera picture and data for the dashboard               |
| `control.json`                 | Commands from the dashboard to the camera (for example Stop) |

---

## 7. Limitations and privacy

- The standard AI model only knows everyday objects (bottle, cup, bag, chair...). It does **not** know garbage bags or mattresses.
  Bottles, cups and bags are stand-ins for the demo. A real deployment needs a model trained on waste images
  (for example from the TACO dataset or Roboflow Universe, plus photos from the real site). Use it with `--model best.pt`.
- It detects **abandoned objects**, so a person who puts something down and returns later could cause a false alarm.
  That is why the dashboard has human review (Reject).
- Lighting, camera angle and blocked views affect accuracy. Test at the real site.
- By default, photos and recordings show real people (testing mode). Before any real use: get approval from the JMB/MC,
  put up signs, restrict who can see the footage, and turn on `--blur`, in line with Malaysian PDPA requirements.
#   E c o W a t c h _ T 1 1 _ G 2  
 #   E c o W a t c h _ T 1 1 _ G 2  
 