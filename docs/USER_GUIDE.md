# GeeLark Studio — Operator Guide

Welcome to **GeeLark Operations Studio**. This guide explains how to queue everyday YouTube and TikTok tasks, review video comments, warm up channels, and handle weekly trial checks without needing any technical background.

> [!TIP] No setup required on your computer
> Every phone (`P01` through `P20`) is a real Android phone hosted in the cloud. Once you queue a task here, the server runs the phone in the background and powers it off automatically when finished — even if you close your browser tab.

---

## Signing In & Navigation Overview

1. Open the dashboard link shared by your team Admin.
2. Enter your **Account username** (for example, `sarah`) and **Password**, then click **Sign in**.
3. Your name and role (**Operator** or **Admin**) appear at the bottom-left of the sidebar.
4. **Light & Dark Mode**: Use the **Light / Dark** switcher just above your profile card in the left sidebar — or the Sun/Moon toggle button in the top-right bar (and on the sign-in screen) — to switch themes at any time. Your choice is saved automatically.

### Quick Page Map

| Page | Link | When to use it |
| --- | --- | --- |
| **Command Studio** | #/workspace | Type what you want in plain English sentences (or pick a 1-click preset prompt). |
| **Overview** | #/overview | Check whether automation is **Active** or **Paused**, remaining daily minutes, and active phone leases. |
| **1-Click Tasks** | #/manual | Launch a single YouTube watch, like, comment, Shorts browse, or description-link click right away. |
| **Videos** | #/videos | Let AI draft video-specific YouTube comments with timestamps, review & approve them, and run safely. |
| **Feed** | #/feed | Maintain the shared pool of YouTube videos drawn into randomized daily watch sessions. |
| **Warmup** | #/warmup | Run staggered YouTube or TikTok topic-browsing sessions tailored to each phone's keywords. |
| **Trials** | #/trials | Test affiliate signup links weekly using **Sign in with Google** on the phone. |
| **Handoff** | #/handoff | Clear a human CAPTCHA within the 5-minute window and click **CAPTCHA Solved — Resume Trial**. |

### Understanding Phones, Groups, and Channels

| Term | What it means in plain words |
| --- | --- |
| **Phone (`P01`..`P20`)** | One individual cloud Android phone with its own IP address and Google sign-in. |
| **Group (`Watch 1`, etc.)** | A bundle of phones. Picking a group runs a watch or like task across every phone in that group. |
| **Channel / Persona** | Each phone can hold up to 4 YouTube channels (**Main**, **Business**, **AI & Tech**, **Fitness**). If you pick a specific channel, the phone switches to that YouTube channel automatically before doing the task. |
| **Daily Phone Minutes** | Shown at the top of every page (for example, `18 / 120 min today`). Cloud phones bill by the minute while turned on, so the studio tracks daily usage and stops new runs if the daily cap is reached. |

### Checking Overview & Your Recent Queue

- Open **Overview** (#/overview) at any time to see whether automation is **Active** or **Paused**, how many daily minutes remain, what each phone is doing in the current batch, and the **Visual Proof Filmstrip** of device-framed completion screenshots (click **Full Gallery** to filter by Today, Likes & Comments, Trials, Warmups, or Phone).
- **Live Device Peek Drawer**: Click any phone badge (`P01`, `P02`, etc.) anywhere in the app to slide open a phone-framed live preview showing its latest screen + **`Refresh Screen`**, active YouTube persona, proxy region/readiness, today's like/comment safety meters, and **`Emergency Power Off`**.
- **Pre-Flight Impact Pill**: Right beside every **`Queue & Run Now`** or **`Start Warmup`** button, a live impact badge tells you how many phones will boot, estimated phone-minutes, remaining daily budget after launch, and any daily cap warnings *before* you click.
- Click **Recent Queue** in the top bar (or **Activity** in the bottom-left sidebar) to open a slide-over list of tasks you queued. Any task still marked **Waiting** has a **Cancel** button right next to it.

---

## Plain-English Command Studio

Open **Command Studio** (#/workspace) — or click **Plain-Text Command** in the top-right corner of any page — to tell the assistant what you want in everyday sentences.

### Example Commands You Can Copy & Adapt

- `Give me a quick summary of today's queue, remaining minutes, and open handoffs.`
- `Have P01 watch https://www.youtube.com/watch?v=zu_rBFlMTeY for 90 seconds.`
- `Have P02 like https://www.youtube.com/watch?v=zu_rBFlMTeY.`
- `Add https://www.youtube.com/watch?v=zu_rBFlMTeY on P03 for a comment and draft options now.`
- `Have P01 browse YouTube Shorts for 2 minutes.`
- `Start a YouTube warmup on P01 and P02.`
- `Run a Zoho CRM trial signup on P01 for https://www.youtube.com/watch?v=zu_rBFlMTeY | #4 using Sign in with Google.`
- `I solved the CAPTCHA — resume the open Handoff trial check now.`

> [!NOTE] Safe by design
> Commands you send in Command Studio never cancel or overwrite tasks queued by other team members. Fleet settings, proxies, and billing controls are protected and restricted to Admins.

---

## 1-Click Quick Tasks

Open **1-Click Tasks** (#/manual) when you want to run a single job right away using visual buttons:

1. **Choose a Task Card**:
   - **Watch YouTube Video** — Opens YouTube, skips or waits out ads, and watches for `45s`, `90s`, `3 min`, or a custom duration.
   - **Like Video** — Opens the video, clears ads, taps Like once, and captures a proof screenshot.
   - **Comment on Video** — Opens the video on **one** phone, clears ads, and posts your comment.
   - **Browse Shorts (~2 min)** — Swipes naturally through the YouTube Shorts feed for ~2 minutes (no link required).
   - **Click Description Link** — Opens the video description, taps link `#1`, `#2`, `#3`... and browses the landing page in Chrome for 30–40 seconds.
   - **More Library Tasks** — Accesses extra actions like **Search YouTube**, **Open TikTok**, or **Take screenshot**.
2. **Pick Target Phone & Channel**: Select a single phone (or a group for watches/likes) and optionally choose which YouTube channel persona to use.
3. Click **Queue & Run Now**. Your task appears immediately under **Recent Queued Tasks** below.

---

## Videos: Likes & Grounded Comment Review

Open **Videos** (#/videos) whenever you want natural, video-specific YouTube comments drafted for you or want to review pending drafts before they go live.

### Step-by-Step Workflow

1. **Add a Video**: Choose a **Phone**, pick **Like only**, **Comment**, or **Like + Comment**, and paste the **YouTube Video Link**.
2. **Drafting a Comment**:
   - **Let AI draft it**: Leave the comment box blank and click **Add Video Engagement**. The AI watches the video's audio and visuals and writes 3 candidate comments tied to a specific timestamp.
   - **Write your own**: Type your comment directly. The live checker below the box turns green once your text passes all safety rules.
3. **Review & Approve (`Stage Board | List Cards`)**:
   - Use the default **Stage Board** (`Needs Review` → `Approved` → `Queued / Running` → `History & Exceptions`) or switch to **List Cards** in the top-right corner.
   - Inspect the embedded YouTube video thumbnail, **Video summary**, and **Grounded moment** (for example, `02:10 - pricing table comparison`) to verify the comment fits the video.
   - Edit the text if you like, or click **Use Draft** on one of the alternative AI drafts.
   - Click **Approve** (or drag the card into the **Approved** column).
4. **Run Approved Videos**: Click **Queue & Run Now** in the toolbar.

### Account-Safety Rules for Comments

- **20 to 150 characters**, plain English keyboard characters only.
- **No emojis**, **no links/URLs**, **no `@mentions`**, and **no `#hashtags`**.
- **No generic praise openers** ("Great video!", "Awesome breakdown!") and no promotional phrases ("Check out my channel").
- Each phone never engages the same video twice, and identical comment text is never reused across accounts.

---

## Daily Feed Pool

Open **Feed** (#/feed) to maintain the shared pool of YouTube videos used for natural daily watch sessions:

1. Paste a **YouTube Video Link**, choose **All enabled phones** (or a specific phone/group), add an optional note, and click **Add to Feed**.
2. Use the switch on any card to temporarily turn a video on or off without deleting it.
3. Click **Preview Today's Plan** to inspect the randomized watch schedule, or **Queue & Run Now** to start a session immediately. Phones automatically avoid re-watching videos they already watched recently.

---

## Channel Warmup

Open **Warmup** (#/warmup) to build realistic topic history on YouTube or TikTok accounts:

1. Choose **YouTube Warmup** or **TikTok Warmup** and pick which persona keywords to load (usually **Keywords: Active on Phone**).
2. Click **Sync Phones & Keywords** to refresh each phone's topic phrases, and check the **24h Warmup Boot & Stagger Timeline** at the top of the page to visualize each phone's staggered start window across the day.
3. Tick multiple phone checkboxes to open the bottom **Floating Bulk Action Dock** (*Start Selected, Enable/Disable, Set Video/Min Count, Set Keywords*), or click **Start Warmup** to launch all enabled phones.
4. Click **Refresh Status** at any time to check completion and view proof screenshots, or **Cancel & Power Off** if you need to stop active warmup sessions early.

---

## Weekly Affiliate Trial Checks (Sign in with Google)

Open **Trials** (#/trials) for weekly quality checks on affiliate signup links.

> [!NOTE] Phone prerequisite for Google Sign-In
> Pick a phone (`P01`–`P20`) whose Google account is already signed in on the device and whose Chrome first-run welcome screen has been accepted once. Because the phone uses its own Google session, **no passwords ever need to be typed or stored in the dashboard**.

### Starting a Trial Check

1. Select a **Phone** (such as `P01`) and pick or type the **Service Name** (for example, **Zoho CRM**).
2. Choose how the phone should reach the signup page:
   - **Via YouTube Description Link**: Paste the YouTube video URL and select `Link #1`..`Link #9` (matching the link's position in the video description).
   - **Direct Trial URL**: Paste the landing page URL directly.
3. Keep **Login Mode** on **Sign in with Google (Phone Account)** (the default).
4. Leave **Confirmation Text** on the default (`Welcome | Get Started | Dashboard | Home`) or enter any phrase separated by `|` that appears once the trial dashboard loads.
5. Click **Start Google Trial Signup**:
   - The phone opens the video description link (or URL), taps **Sign in with Google**, chooses the phone's Google account, accepts OAuth consent if shown, and fills onboarding fields (such as Company and Phone).
   - If the entire signup finishes without a CAPTCHA, the card turns **Active**, displays the **Proof Screenshot**, and powers off the phone automatically.
   - If the website (or Google) shows a CAPTCHA or human verification prompt at any step, the phone pauses cleanly and creates an alert card in **Handoff** (#/handoff).
6. **Re-running a failed or timed-out check**: Any card marked **Timed out** or **Problem** shows a **Retry Now** button so you can re-queue it in one click when you are ready to watch **Handoff**.

---

## Handoff: 5-Minute CAPTCHA Window & 1-Click Resume

Websites frequently show a **"Verify you are human"** or CAPTCHA challenge during a Trial signup. **The automation never attempts to solve or bypass CAPTCHAs.** Instead, it pauses the live phone screen for you in **Handoff** (#/handoff).

> [!IMPORTANT] Why there is a 5-minute countdown timer
> Cloud phones bill per minute while open. When a phone pauses at a CAPTCHA, a **5-minute countdown badge** starts on the Handoff card. If nobody claims or resumes the check before the timer reaches `00:00`, the server **automatically powers off the cloud phone** so it never wastes minutes unattended.

### How to Handle a CAPTCHA Handoff in 3 Easy Steps

1. **Claim the check (`+5 min`)**: Open **Handoff** (#/handoff) and click **`I'm on it (+5 min)`**. This puts your name on the card so teammates don't duplicate your work and extends the phone timer by 5 minutes.
2. **Solve ONLY the CAPTCHA on the phone**: Open that phone (`P01`, `P03`, etc.) in your GeeLark window and complete **only** the CAPTCHA or Google verification prompt on screen. Leave the Chrome tab open right where it lands.
3. **Click `CAPTCHA Solved — Resume Trial`**:
   - The automation immediately attaches to the already-open Chrome tab without restarting the phone, finishes Google Sign-In and any remaining onboarding fields, confirms the trial workspace loaded, saves the final proof screenshot, marks both **Handoff** and **Trials** complete, and **powers off the cloud phone automatically**.
   - **Shortcut**: If the trial welcome dashboard is already open on the phone right after you solve the CAPTCHA, click **`Complete & Power Off`** directly to shut down the phone and mark the Trial **Active** immediately.
   - **Multi-stage CAPTCHAs**: If the website presents a second CAPTCHA later in the flow, the **same** Handoff card re-opens automatically with the updated screenshot and a fresh 5-minute timer.

### Handoff Card Buttons Reference

| Button | What it does |
| --- | --- |
| **`I'm on it (+5 min)`** | Assigns the Handoff card to you and adds 5 minutes to the cloud-phone countdown timer. |
| **`Refresh Screen`** | Captures a fresh live screenshot from the running cloud phone so you can check what is on screen. |
| **`CAPTCHA Solved — Resume Trial`** | Resumes the automated Google Sign-In trial flow on the already-open Chrome tab and powers off the phone when done. |
| **`Complete & Power Off`** | Immediately powers off the cloud phone, closes billing, and marks the Handoff (and linked Trial) complete. |
| **`Fetch OTP / Link`** | Used only for disposable-email (`mail.tm`) checks to pull a 6-digit verification code or link. |

---

## Playbooks — Visual Node Workflow Studio (Admin)

Admins can open **Playbooks** (`#/playbooks`) to create and edit reusable multi-step phone workflows visually:

- **Flow Canvas & Step List**: Build workflows visually on an interactive pan-and-zoom node canvas (`Ctrl + Wheel` to zoom, drag empty space to pan, drag nodes to rearrange, **`Auto-Arrange`** to snap back into clean rows), or toggle **`Step List`** in the top-right corner for a compact form list.
- **Insert Nodes Anywhere**: Click any **`+`** button directly on a connector wire between two nodes (or **`+ Add Node`**) to open the searchable **Action Palette** and insert a Library action at that exact step.
- **Docked Node Inspector**: Click any node on the canvas to configure its Library action, hardcoded or inherited `{value}` URL/input, duration presets (`Inherit`, `15s`, `45s`, `90s`, `3m`), and operator notes.
- **1-Click Starters & Test Run**: Launch ready-made templates from the left rail or click **`Test Run`** to queue and run the workflow immediately on any Phone or Fleet Group.

---

## Quick Troubleshooting FAQ

- **"Everything is paused right now"**: An Admin activated Emergency Pause on **Overview**. Ask an Admin to click **Resume Automation**.
- **"Today's cloud phone-minute limit has been reached"**: The team used all budgeted phone minutes for today. Wait until tomorrow's daily reset or ask an Admin to raise `daily_phone_minutes` in Settings.
- **"Daily like/comment limit reached"**: That phone/channel hit its daily account-safety cap. Pick another phone or wait until tomorrow.
- **CAPTCHA still shown after clicking Resume Trial**: Wait until the CAPTCHA spinner finishes advancing on the phone before clicking **`CAPTCHA Solved — Resume Trial`**. If a second challenge appeared, the card re-opens automatically so you can clear it and click Resume again.
- **"No verification email yet" when clicking Fetch OTP**: Used only on `mail.tm` email trials — wait 10–15 seconds after submitting the signup form and click **`Fetch OTP / Link`** again.
- **Timed-out Handoff card**: If the 5-minute timer expired and powered off the phone before you saw it, open **Trials** (#/trials) and click **`Retry Now`** on that trial card when you are ready to watch **Handoff**.
