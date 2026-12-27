# ED Queue Assistant (RAPID-Q thesis prototype, version 6)

A small multi-user web app for an emergency department. Runs only on your computer at http://127.0.0.1:5000.
Risk flags support, and never replace, clinical judgement. Not validated for clinical use.

## Run it
Windows: double-click `run.bat`.  Mac/Linux: `./run.sh`.  Then open http://127.0.0.1:5000  (Python 3.10+).
If it prints "Could not load the saved models" (scikit-learn version difference), rebuild them:

    python train4.py frames.pkl          (main model: trained on NHAMCS 2018-2021, about 1-2 minutes)
    python train.py ED_2021_Redownload.xlsx ED_2022_Complete.xlsx   (earlier 2021-only version)

The risk model in `models/` is the thesis main model: random forest trained on NHAMCS 2018-2021 (46,988 visits,
1,369 critical), tested once on 2022: AUROC 0.825, AUROC within ESI 3-5 0.777 (ESI alone 0.648); the fixed cutoff
flags 10.8% of ESI 3-5 patients and caught 34.8% of the critical ones (95% CI 27.6-42.7%).

To run from VS Code: open this folder, open a terminal, run `pip install -r requirements.txt`, then `python app.py`.

## Version 6 (December 2026)
- **New look:** cleaner layout, a two-row top bar, a registration form in three numbered steps (patient, arrival,
  vital signs) and a clearer result card. Three colour themes: Teal (default), Night (dark) and Sand (warm);
  switch with the **Theme** button.
- **One RAPID-Q scoring module, two outputs:** the risk flag and the QUICK label are shown together on the result card.
  "ML flag" is now called **risk flag** everywhere.
- **Warning limits match the thesis and its sources:** pulse above 100 or 50 and below, breathing rate above 20 or
  8 and below, SpO2 below 92%, systolic BP 100 and below or above 180, temperature 100.4 F and above or below 96.8 F,
  pain 7/10 and above, and arrival by ambulance (ESI handbook, SIRS, qSOFA, ACC/AHA, NEWS2). Age is no longer shown as
  a reason. Values past a limit are outlined in amber while typing. These limits explain the flag; they are not the
  model's rule.
- **Flag performance** is shown with the thesis figures: 34.8% of critical ESI 3-5 patients caught (95% CI 27.6-42.7%),
  10.8% flagged, 6.9% of flagged critical, AUROC 0.777 versus 0.648 for ESI alone.
- The model files are unchanged. All 143 automated checks pass (`python tests_app.py`).

## How it works
1. **Sign in / Create account.** Enter hospital, username, password. Create an account as Nurse or Doctor.
2. **New hospital = one-time setup.** The first person to use a hospital name is asked how many doctors and
   nurses are on duty. Later users of the same hospital are not asked again. Staffing can be edited from the
   dashboard at any time (button "Edit staffing").
3. **Nurse screen.** Register a patient (vitals, complaint group, ESI). The model flags the top 10% risk among
   ESI 3-5; flagged patients move ahead of ordinary ESI 3, never ahead of ESI 1-2 ("protected promote").
   Flags can be accepted or dismissed. Mistaken entries can be removed.
4. **Doctor screen.** "Call next patient" takes the first patient in the queue. The number of patients in
   consultation at once cannot exceed the doctors on duty. "Finish" frees the doctor.
5. **Wait times.** The banner and each row show expected waits. They are computed by replaying the queue:
   each doctor on duty takes the next patient when free; a consultation lasts the average time for its ESI level
   (ESI 1: 40, 2: 30, 3: 22, 4: 14, 5: 10 minutes; see `SERVICE_MIN` in `queue_logic.py`). These averages are
   ASSUMPTIONS, not measured data. Nurses are used for the "waiting per nurse" figure only; they do not
   change the doctor wait estimate.

To try it with two roles at once, sign in as a nurse in one browser window and as a doctor in a private window
(they use separate sessions). "Demo tools" adds de-identified 2022 survey visits for demonstrations.

## Data and accounts
Everything is stored in `data/ed_app.sqlite` (accounts with hashed passwords, staffing, patients). Delete the
`data` folder to start from scratch. Anyone who knows a hospital's name can create an account there; a real
deployment would need invitations, audit logging and proper security review.

## Files
- `app.py` web app, accounts, API       - `queue_logic.py` ordering + wait estimates
- `scoring.py` model scoring            - `edml.py` cleaning + features (shared with training)
- `train.py` trains both models         - `rfv_labels.py` complaint-group labels
- `templates/`, `static/` front end     - `models/` saved models, cutoff, demo patients, test metrics
- `tests_app.py` run with `python tests_app.py`

## Known limits
- Model trained on US survey data (2 years, ~300-400 critical cases a year). Needs local validation before real use.
- Chronic conditions are not used (chart data, not triage data); this costs about 0.02 AUROC within ESI 3-5.
- Most flagged patients are not critical: a flag means "look again". Risk is shown as a percentile.
- Waiting-time savings quoted in the thesis came from the simulation with an earlier model; re-run the simulation
  with this exact model and fixed cutoff before quoting them for this app.

## What changed in version 2 (doctor-friendly design)
- **Why is this patient here?** Every reordered or flagged row explains itself in one plain sentence
  (moved up by the ML flag, waiting for acceptance, or flag dismissed). Routine rows stay quiet.
- **ESI 1-2 band.** ESI 1-2 patients sit in a red band at the top. The screen states that flags never move
  anyone above it.
- **Alerts only when action is needed:** any ESI 1-2 waiting, ESI 3-5 past their target wait, or all doctors
  busy with a long queue. Alerts use colour, an icon and words together.
- **Target-wait bars** per row. Targets are time to doctor by ESI: 1 immediate, 2 = 10, 3 = 30, 4 = 60, 5 = 120 min
  (assumed display targets, not taken from a verified source; change `TARGET_MIN` in `queue_logic.py` to your hospital's policy).
  They are shown only and do not change the queue order.
- **Median and 90th-percentile wait** for the shift, not just the average.
- **"Left" button** records a patient who left before being seen (counted as LWBS). **"Remove"** is only for entries
  made by mistake and is not counted.
- **Nurse form:** implausible vitals are highlighted and must be confirmed ("Add anyway"); **Undo** removes the
  patient just added.
- **Head of ED role** (choose it when creating an account) opens a read-only **ED overview**: waiting now by ESI,
  door-to-doctor median / 90th percentile / % within target, LWBS rate, flags raised / accepted / dismissed,
  and arrivals per hour against doctor capacity (with a table view). Nurses and doctors can open it from
  the "ED overview" button.
- **Dark mode** button, **tablet sizing** (larger touch targets; on narrow screens the queue comes straight
  after the main action), **offline banner** if the server stops answering, refresh every 5 seconds.
- Databases made by version 1 are upgraded automatically on start; no data is lost.

Not measured: boarding, bed occupancy, time-critical pathways and 72-hour returns. These need hospital
information-system data and are listed on the overview so the gap is visible.

Tests: `python tests_app.py` (all checks must print PASS).

## Version 3: automatic call-next, QUICK label, assistant

### Automatic call-next (doctors)
Tick **Call my next patient automatically** on the doctor screen. When you press **Finish and take next patient**,
or when you are free and someone arrives, the next patient in queue order is given to you at once. The same cap
applies (consultations never exceed doctors on duty), the doctor free longest gets the next patient, and the
switch turns off when you sign out so patients are never assigned to someone who left.

### QUICK label (second model)
A second random forest predicts which ESI 3-5 patients will be **sent home with no blood test and no CT, MRI,
ultrasound or other advanced imaging** (X-ray, urine dipstick, swabs and ECG allowed): fast-track candidates.
Trained on NHAMCS 2018-2021, tested once on 2022: AUROC 0.86 among ESI 3-5 (ESI alone 0.73), 0.79 within ESI 3.
79% of patients labelled QUICK really were quick (72% within ESI 3). Cutoff fixed beforehand on training data
(out-of-fold precision 80%).
- By default the label is **information only** (teal QUICK tag; the nurse sees it after registering).
- **Quick-first (30-min guard)** in the top bar (off by default) puts QUICK patients after ESI 1-2 and flagged
  patients but before ordinary ESI 3-5, and lets any ordinary patient who has waited 30 min go ahead of them.
  In the simulation this cut the average wait by about 3-13 min versus protected promote, but complex ESI 3 patients
  waited longer (95th percentile +9 to +36 min) and missed critical patients waited about 2-4 min longer. Without the
  guard the average fell much more but complex patients were starved (95th percentile up by hours). Hence: off by default.

### ED assistant (chat button, bottom right)
Ask about the queue ("who is next?", "why is ED-0012 ahead of ED-0009?", "who is past target?", "door-to-doctor today?")
or ask it to do something ("call next", "finish", "dismiss flag ED-0007", "ED-0012 left", "auto call on").
- **Actions are only proposed**: you press Confirm (or Cancel). Same role rules as the buttons; Head of ED is read-only.
- **No clinical advice**: diagnosis, treatment and dosing questions are declined.
- **Patients are referred to by code**; names typed by nurses are never sent to the assistant.
- **Two modes.** Without an API key it uses a built-in offline helper (nothing leaves your computer; understands short
  requests, type `help`). With a key it uses Claude through the Anthropic API, which understands free questions:

      PowerShell:   $env:ANTHROPIC_API_KEY="sk-ant-..."   then   py app.py
      Mac/Linux:    export ANTHROPIC_API_KEY=sk-ant-...      then   python3 app.py
      Optional:     ED_ASSISTANT_MODEL (default claude-sonnet-5-5)

  An API key is paid per use (console.anthropic.com). In Claude mode the queue data shown to the assistant (codes,
  ESI, ages, vitals, waits) is sent to Anthropic; a real hospital would need a data-processing agreement first.
  If the service cannot be reached, the offline helper answers instead.

## Version 4: fast-track queue
**Edit staffing -> Fast track**: set the fast-track staff on duty (a nurse practitioner or doctor; 0 = no fast track)
and who is sent there at registration: *ESI 4-5* (the usual rule) or *patients labelled QUICK* (ESI 3-5).
ESI 1-2 and ML-flagged patients always stay in the main ED.
- Fast-track patients wait in their own queue (first come first served) and do not use a main-ED doctor slot.
- **Nurses**: tick *I am working in fast track* to call and finish fast-track patients (and use automatic call-next).
  **Doctors**: switch *Main ED / Fast track* in the My patient card.
- **Move a patient** either way with *-> Fast track* / *-> Main ED* (e.g. when tests or admission turn out to be
  needed). Their arrival time is kept.
- **Flex rules** (as simulated): an idle main-ED doctor takes the oldest fast-track patient; idle fast-track staff take
  the first ESI 3-5 patient of the main queue, never ESI 1-2.
- Simulation result (quick/fasttrack_*.csv): with the fast-track clinician as EXTRA staff everyone waits much less;
  routing by QUICK instead of ESI 4-5 leaves complex ESI 3 and critical patients better off, at the cost of a few
  minutes for quick patients. With the SAME total staff, a separate fast track is worse for critical and ESI 1-2
  patients than one shared queue.

## Version 5: area screen and shifts
After signing in you choose **Main ED** or **Fast track** on a screen with two big buttons. Each shows how many
patients are waiting, the longest wait, ESI 1-2 waiting, and the staff on shift there. Choosing an area offers
**Start shift here** (Morning 08-16, Evening 16-24, Night 00-08) or **Just look**. The area page shows an
**On shift** panel with names, roles, shift and start time; *Change area* returns to the area screen and
*End my shift* removes your name from the board (and switches automatic call-next off). Waiting-time estimates
still use the planned staffing numbers (Edit staffing); the panel warns when fewer doctors are signed in on shift.
The Head of ED gets the same screen with an *ED overview* button.

## Fine-tuning check (v5.1)
`tune.py` compared 55 settings (30 random forest, 20 gradient boosting, 4 logistic regression) with
hospital-grouped 5-fold cross-validation on 2018-2021. The best (random forest, 500 trees, leaf 10, depth 16)
was only 0.003 higher in CV AUPRC and slightly worse on 2022 (caught 33.7% vs 34.8% of critical ESI 3-5
patients), so the app keeps the original model.
