# Meeting Availability App

A small Flask app for four participants in London, Miami, St. Louis, and Los Angeles to select half-hour meeting slots.

## Features

- Shows half-hour slots from `9:00 AM` to `5:00 PM` in London time.
- Always offers a rolling scheduling window from tomorrow through the next seven days.
- Converts every slot into all four participant time zones.
- Stores availability in SQLite.
- Lets each participant enter a first name and email, save a draft, reset choices, and final confirm.
- Sends an SMTP email to the app owner and all participant recipients when all four confirm an overlapping slot.
- Sends update emails when a participant saves a draft, final confirms, or resets selections.
- Includes a reset-all action for clearing test data between runs.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Set the SMTP values in `.env`, then run:

- `OWNER_EMAIL` is the app owner's email.
- `LONDON_EMAIL`, `MIAMI_EMAIL`, `ST_LOUIS_EMAIL`, and `LOS_ANGELES_EMAIL` are optional defaults. Participants can replace them from the web UI.
- `SCHEDULING_DAYS_AHEAD` defaults to `7` if you want to keep the rolling future-week behavior.
- `DATABASE_PATH` defaults to `availability.db` locally and can point to a persistent disk path when deployed.

```bash
python app.py
```

Open `http://127.0.0.1:5000`.

## No-console launch

- Double-click [start_app_silent.vbs](C:/AnnWang_CPP/Codex/Project1/start_app_silent.vbs) to run the app in the background without an open terminal window.
- Double-click [stop_app.bat](C:/AnnWang_CPP/Codex/Project1/stop_app.bat) to stop that background copy later.

## Public deployment

This repo now includes [render.yaml](C:/AnnWang_CPP/Codex/Project1/render.yaml) so you can deploy it to Render and give participants a public URL.

Basic flow:

1. Push this project to GitHub.
2. Create a new Render account or sign in.
3. Create a new Blueprint deployment from the GitHub repo.
4. In Render, fill in the missing environment variables:
   - `OWNER_EMAIL`
   - `MAIL_FROM`
   - `SMTP_HOST`
   - `SMTP_USERNAME`
   - `SMTP_PASSWORD`
   - `LONDON_EMAIL`, `MIAMI_EMAIL`, `ST_LOUIS_EMAIL`, `LOS_ANGELES_EMAIL` if you want defaults
5. Deploy and use the Render URL that gets created.

The included Render config also mounts a persistent disk so the SQLite database is not lost between restarts.
