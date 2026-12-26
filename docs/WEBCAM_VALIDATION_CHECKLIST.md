# KI.AI — Real Human Webcam Validation Checklist & Protocol

This document separates automated synthetic landmark validation from human-subject live camera validation. Automated synthetic benchmarks verify code math and classification logic, **not** physical camera framing, optical lighting, clothing occlusion, or human flexibility variation.

## Privacy & Consent Gate
- Confirm informed consent before testing with participants.
- KI.AI processes video locally in browser memory via MediaPipe; **no raw video frames are saved or uploaded**.
- Record only structured metrics (`pose_detected`, `score`, `hold_seconds`, `feedback_issued`, `lighting_note`).

## 12 Core Poses — Multi-Condition Test Matrix

Execute every pose on MacBook Air M1 Chrome/Safari (`1280x720`) and mobile viewport:

| # | Pose | Conditions to Verify | Pass Criteria | Recorded Result |
| :--- | :--- | :--- | :--- | :--- |
| 1 | Tadasana | Front view, bright vs dim lighting, tall & short distance (`2m` / `3.5m`) | Detected cleanly; `score >= 78%`; wall-clock hold timer ticks smoothly | Pending human test |
| 2 | Virabhadrasana II | Left lead AND mirrored right lead; shallow vs 90° bend | Mirror switch triggers correct limb cues; wrong knee cue never inverted | Pending human test |
| 3 | Vrikshasana | Left leg up, right leg up, unstable wobble test | Timer pauses cleanly on foot drop / instability and resumes silently | Pending human test |
| 4 | Trikonasana | Side stretch left & right | Lateral shoulder line stays consistent | Pending human test |
| 5 | Utkatasana | Front & 45° profile, stiff hip variation (Beginner tolerance) | Beginner tolerance adapts fairly without passing standing Upright | Pending human test |
| 6 | Bhujangasana | Prone on mat facing left vs facing right | Never misclassified as Dancer/Standing; holds only on floor extension | Pending human test |
| 7 | Balasana | Prone resting child pose, low lighting near mat | Tracking confidence warns gracefully if limbs occluded | Pending human test |
| 8 | Adho Mukha Svanasana | Profile view across mat; bent vs straight knees | Distinguishes hinge angle accurately from plank/child | Pending human test |
| 9 | Setu Bandhasana | Supine floor bridge view | Hip lift tracked; resting flat triggers adjustment cue | Pending human test |
| 10 | Dhanurasana | Prone backbend holding ankles | Distinct from Cobra (`Bhujangasana`) via symmetric knee flexion | Pending human test |
| 11 | Natarajasana | Standing left & right balance facing either direction | Never overlaps with prone Cobra; torso & standing leg drop hold valid | Pending human test |
| 12 | Sukhasana | Seated cross-legged breathing | Spine upright; transitions smoothly | Pending human test |

## Cross-Cutting Live Practice Checks
- [ ] **Stationary Wrong-Pose Rejection:** Stand still in Tadasana while session expects Warrior II — score remains `<= 45%` and hold timer stays paused.
- [ ] **Voice Cooldown & Stop Button:** Repeat an alignment error for 15 seconds — spoken correction throttles cleanly without frame-spam, and clicking **STOP VOICE** halts `speechSynthesis` within `<150ms`.
- [ ] **Privacy Kill on Navigation & Tab Hide:** Switch to `Overview` or switch browser tabs mid-session — browser camera LED extinguishes immediately and requires manual resume.
- [ ] **10-Minute Extended Endurance Run:** Monitor Activity Monitor / Chrome Task Manager over a continuous 10-minute session for steady FPS, bounded RAM, and zero duplicate session records upon completion.
