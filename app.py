from __future__ import annotations

import os
import smtplib
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo

from flask import Flask, flash, g, redirect, render_template, request, url_for
from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent
DATABASE_ENV = os.environ.get("DATABASE_PATH", "availability.db")
DATABASE_PATH = Path(DATABASE_ENV)
if not DATABASE_PATH.is_absolute():
    DATABASE_PATH = BASE_DIR / DATABASE_PATH
APP_PID_PATH = BASE_DIR / "app.pid"
load_dotenv(BASE_DIR / ".env")

OWNER_EMAIL = os.environ.get("OWNER_EMAIL", "owner@example.com")
SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.example.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
SMTP_USE_TLS = os.environ.get("SMTP_USE_TLS", "true").lower() == "true"
MAIL_FROM = os.environ.get("MAIL_FROM", OWNER_EMAIL)

LONDON_TZ = ZoneInfo("Europe/London")
PARTICIPANTS = {
    "london": {"label": "London", "timezone": "Europe/London"},
    "miami": {"label": "Miami", "timezone": "America/New_York"},
    "st_louis": {"label": "St. Louis", "timezone": "America/Chicago"},
    "los_angeles": {"label": "Los Angeles", "timezone": "America/Los_Angeles"},
}
PARTICIPANT_EMAILS = {
    "london": os.environ.get("LONDON_EMAIL", ""),
    "miami": os.environ.get("MIAMI_EMAIL", ""),
    "st_louis": os.environ.get("ST_LOUIS_EMAIL", ""),
    "los_angeles": os.environ.get("LOS_ANGELES_EMAIL", ""),
}

DAY_START_HOUR = int(os.environ.get("DAY_START_HOUR", "9"))
DAY_END_HOUR = int(os.environ.get("DAY_END_HOUR", "17"))
SLOT_MINUTES = 30
SCHEDULING_DAYS_AHEAD = int(os.environ.get("SCHEDULING_DAYS_AHEAD", "7"))
APP_HOST = os.environ.get("APP_HOST", "127.0.0.1")
APP_PORT = int(os.environ.get("APP_PORT", "5000"))

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("FLASK_SECRET_KEY", "dev-secret-key")


@dataclass(frozen=True)
class SlotView:
    slot_key: str
    slot_date: date
    slot_date_label: str
    participant_labels: dict[str, str]


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exception: BaseException | None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db() -> None:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATABASE_PATH)) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS participants (
                participant TEXT PRIMARY KEY,
                first_name TEXT NOT NULL DEFAULT '',
                email TEXT NOT NULL DEFAULT '',
                confirmed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS availability (
                participant TEXT NOT NULL,
                slot_key TEXT NOT NULL,
                PRIMARY KEY (participant, slot_key)
            );

            CREATE TABLE IF NOT EXISTS participant_days (
                participant TEXT NOT NULL,
                day_key TEXT NOT NULL,
                PRIMARY KEY (participant, day_key)
            );

            CREATE TABLE IF NOT EXISTS notifications (
                slot_key TEXT PRIMARY KEY,
                sent_at TEXT NOT NULL
            );
            """
        )
        for participant_key in PARTICIPANTS:
            conn.execute(
                """
                INSERT OR IGNORE INTO participants (participant, first_name, email, confirmed_at)
                VALUES (?, '', '', NULL)
                """,
                (participant_key,),
            )
        conn.commit()


def normalize_participant_state() -> None:
    with closing(sqlite3.connect(DATABASE_PATH)) as conn:
        valid_day_keys = {day_key_for(target_date) for target_date in allowed_dates()}
        valid_slot_keys = {
            slot_key_for(slot)
            for target_date in allowed_dates()
            for slot in daterange_slots(target_date)
        }
        conn.executemany(
            "DELETE FROM participant_days WHERE day_key = ?",
            [(day_key,) for day_key in conn.execute("SELECT day_key FROM participant_days").fetchall() if day_key[0] not in valid_day_keys],
        )
        conn.executemany(
            "DELETE FROM availability WHERE slot_key = ?",
            [(slot_key,) for slot_key in conn.execute("SELECT slot_key FROM availability").fetchall() if slot_key[0] not in valid_slot_keys],
        )
        rows = conn.execute("SELECT participant, confirmed_at FROM participants").fetchall()
        for participant, confirmed_at in rows:
            has_days = conn.execute(
                "SELECT 1 FROM participant_days WHERE participant = ? LIMIT 1",
                (participant,),
            ).fetchone()
            if not has_days:
                conn.execute("DELETE FROM availability WHERE participant = ?", (participant,))
                if confirmed_at is not None:
                    conn.execute(
                        "UPDATE participants SET confirmed_at = NULL WHERE participant = ?",
                        (participant,),
                    )
        conn.commit()


def daterange_slots(target_date: date) -> list[datetime]:
    current = datetime.combine(target_date, time(hour=DAY_START_HOUR, tzinfo=LONDON_TZ))
    end = datetime.combine(target_date, time(hour=DAY_END_HOUR, tzinfo=LONDON_TZ))
    slots: list[datetime] = []
    while current < end:
        slots.append(current)
        current += timedelta(minutes=SLOT_MINUTES)
    return slots


def allowed_dates() -> list[date]:
    days: list[date] = []
    current = datetime.now(tz=LONDON_TZ).date() + timedelta(days=1)
    final_day = current + timedelta(days=max(SCHEDULING_DAYS_AHEAD - 1, 0))
    while current <= final_day:
        days.append(current)
        current += timedelta(days=1)
    return days

def day_key_for(target_date: date) -> str:
    return target_date.isoformat()


def slot_key_for(dt: datetime) -> str:
    return dt.astimezone(ZoneInfo("UTC")).isoformat()


def format_slot(dt: datetime, zone_name: str) -> str:
    converted = dt.astimezone(ZoneInfo(zone_name))
    return converted.strftime("%a, %b %d %I:%M %p %Z")


def build_slot_views(target_date: date) -> list[SlotView]:
    slot_views: list[SlotView] = []
    for slot in daterange_slots(target_date):
        slot_views.append(
            SlotView(
                slot_key=slot_key_for(slot),
                slot_date=target_date,
                slot_date_label=target_date.strftime("%A, %B %d, %Y"),
                participant_labels={
                    participant_key: format_slot(slot, details["timezone"])
                    for participant_key, details in PARTICIPANTS.items()
                },
            )
        )
    return slot_views


def build_slots_by_date() -> dict[str, list[SlotView]]:
    return {
        day_key_for(target_date): build_slot_views(target_date)
        for target_date in allowed_dates()
    }


init_db()
normalize_participant_state()


def selected_slots_for(participant: str) -> set[str]:
    rows = get_db().execute(
        "SELECT slot_key FROM availability WHERE participant = ?",
        (participant,),
    ).fetchall()
    return {row["slot_key"] for row in rows}


def selected_days_for(participant: str) -> set[str]:
    rows = get_db().execute(
        "SELECT day_key FROM participant_days WHERE participant = ?",
        (participant,),
    ).fetchall()
    return {row["day_key"] for row in rows}


def confirmed_participants() -> dict[str, bool]:
    profiles = participant_profiles()
    return {
        participant: bool(
            profiles[participant]["confirmed_at"]
            and selected_days_for(participant)
            and selected_slots_for(participant)
        )
        for participant in PARTICIPANTS
    }


def participant_profiles() -> dict[str, dict[str, str | None]]:
    rows = get_db().execute(
        "SELECT participant, first_name, email, confirmed_at FROM participants"
    ).fetchall()
    profiles: dict[str, dict[str, str | None]] = {
        key: {"first_name": "", "email": "", "confirmed_at": None} for key in PARTICIPANTS
    }
    for row in rows:
        profiles[row["participant"]] = {
            "first_name": row["first_name"],
            "email": row["email"],
            "confirmed_at": row["confirmed_at"],
        }
    return profiles


def update_participant_profile(participant: str, first_name: str, email: str) -> None:
    db = get_db()
    db.execute(
        """
        UPDATE participants
        SET first_name = ?, email = ?
        WHERE participant = ?
        """,
        (first_name.strip(), email.strip(), participant),
    )
    db.commit()


def set_participant_confirmed(participant: str, confirmed: bool) -> None:
    confirmed_at = datetime.now(tz=ZoneInfo("UTC")).isoformat() if confirmed else None
    db = get_db()
    db.execute(
        "UPDATE participants SET confirmed_at = ? WHERE participant = ?",
        (confirmed_at, participant),
    )
    db.commit()


def save_availability(participant: str, slot_keys: Iterable[str]) -> None:
    db = get_db()
    db.execute("DELETE FROM availability WHERE participant = ?", (participant,))
    db.executemany(
        "INSERT INTO availability (participant, slot_key) VALUES (?, ?)",
        [(participant, slot_key) for slot_key in slot_keys],
    )
    db.commit()


def save_selected_days(participant: str, day_keys: Iterable[str]) -> None:
    db = get_db()
    db.execute("DELETE FROM participant_days WHERE participant = ?", (participant,))
    db.executemany(
        "INSERT INTO participant_days (participant, day_key) VALUES (?, ?)",
        [(participant, day_key) for day_key in day_keys],
    )
    db.commit()


def grouped_availability() -> dict[str, set[str]]:
    db = get_db()
    grouped: dict[str, set[str]] = {key: set() for key in PARTICIPANTS}
    rows = db.execute("SELECT participant, slot_key FROM availability").fetchall()
    for row in rows:
        grouped[row["participant"]].add(row["slot_key"])
    return grouped


def grouped_days() -> dict[str, set[str]]:
    db = get_db()
    grouped: dict[str, set[str]] = {key: set() for key in PARTICIPANTS}
    rows = db.execute("SELECT participant, day_key FROM participant_days").fetchall()
    for row in rows:
        grouped[row["participant"]].add(row["day_key"])
    return grouped


def fully_matched_slots() -> set[str]:
    grouped = grouped_availability()
    selected_days = grouped_days()
    confirmed = confirmed_participants()
    if not grouped:
        return set()
    if any(not confirmed[key] for key in PARTICIPANTS):
        return set()
    if any(not selected_days[key] for key in PARTICIPANTS):
        return set()
    participant_sets = [grouped[key] for key in PARTICIPANTS]
    if any(not slot_set for slot_set in participant_sets):
        return set()
    return set.intersection(*participant_sets)


def notification_already_sent(slot_key: str) -> bool:
    row = get_db().execute(
        "SELECT slot_key FROM notifications WHERE slot_key = ?",
        (slot_key,),
    ).fetchone()
    return row is not None


def remember_notification(slot_key: str) -> None:
    db = get_db()
    db.execute(
        "INSERT OR IGNORE INTO notifications (slot_key, sent_at) VALUES (?, ?)",
        (slot_key, datetime.now(tz=ZoneInfo("UTC")).isoformat()),
    )
    db.commit()


def send_owner_email(slot_key: str) -> None:
    slot_dt = datetime.fromisoformat(slot_key)
    profiles = participant_profiles()
    recipient_emails = [OWNER_EMAIL]
    cc_emails = []
    confirmed_people = []
    for participant_key, details in PARTICIPANTS.items():
        profile = profiles[participant_key]
        final_email = (profile["email"] or PARTICIPANT_EMAILS[participant_key]).strip()
        if final_email:
            cc_emails.append(final_email)
        display_name = (profile["first_name"] or details["label"]).strip()
        confirmed_people.append(f"{display_name} ({details['label']}) - {final_email or 'email not set'}")
    subject = "Meeting slot matched for all participants"
    body = "\n".join(
        [
            "All four participants confirmed the same meeting time.",
            "",
            f"London: {format_slot(slot_dt, PARTICIPANTS['london']['timezone'])}",
            f"Miami: {format_slot(slot_dt, PARTICIPANTS['miami']['timezone'])}",
            f"St. Louis: {format_slot(slot_dt, PARTICIPANTS['st_louis']['timezone'])}",
            f"Los Angeles: {format_slot(slot_dt, PARTICIPANTS['los_angeles']['timezone'])}",
            "",
            "Confirmed participants:",
            *confirmed_people,
            "",
            "Notification recipients:",
            f"Owner: {OWNER_EMAIL}",
            f"London participant: {(profiles['london']['email'] or PARTICIPANT_EMAILS['london']) or 'not set'}",
            f"Miami participant: {(profiles['miami']['email'] or PARTICIPANT_EMAILS['miami']) or 'not set'}",
            f"St. Louis participant: {(profiles['st_louis']['email'] or PARTICIPANT_EMAILS['st_louis']) or 'not set'}",
            f"Los Angeles participant: {(profiles['los_angeles']['email'] or PARTICIPANT_EMAILS['los_angeles']) or 'not set'}",
        ]
    )

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = MAIL_FROM
    message["To"] = ", ".join(recipient_emails)
    if cc_emails:
        message["Cc"] = ", ".join(cc_emails)
    message.set_content(body)

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20) as smtp:
        if SMTP_USE_TLS:
            smtp.starttls()
        if SMTP_USERNAME:
            smtp.login(SMTP_USERNAME, SMTP_PASSWORD)
        smtp.send_message(message, to_addrs=recipient_emails + cc_emails)


def participant_notification_recipients(actor_participant: str) -> list[str]:
    profiles = participant_profiles()
    recipients = []
    if OWNER_EMAIL:
        recipients.append(OWNER_EMAIL)
    for participant_key in PARTICIPANTS:
        final_email = (profiles[participant_key]["email"] or PARTICIPANT_EMAILS[participant_key]).strip()
        if final_email:
            recipients.append(final_email)
    deduped = []
    seen = set()
    for email in recipients:
        lowered = email.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        deduped.append(email)
    return deduped


def send_participant_update_email(actor_participant: str, action: str) -> None:
    profiles = participant_profiles()
    selected_days = selected_days_for(actor_participant)
    selected_slots = selected_slots_for(actor_participant)
    actor_profile = profiles[actor_participant]
    actor_name = (actor_profile["first_name"] or PARTICIPANTS[actor_participant]["label"]).strip()
    action_label = {
        "save": "saved a draft",
        "confirm": "final confirmed availability",
        "reset": "reset availability",
    }[action]
    day_labels = [
        datetime.fromisoformat(day_key).strftime("%A, %B %d, %Y")
        for day_key in sorted(selected_days)
    ]
    subject = f"{actor_name} {action_label}"
    body_lines = [
        f"{actor_name} ({PARTICIPANTS[actor_participant]['label']}) has {action_label}.",
        f"Email: {(actor_profile['email'] or PARTICIPANT_EMAILS[actor_participant]) or 'not set'}",
        "",
    ]
    if action == "reset":
        body_lines.append("Their selected days and time slots were cleared.")
    else:
        body_lines.append("Selected days:")
        body_lines.extend(day_labels or ["No days selected"])
        body_lines.extend(
            [
                "",
                f"Selected time slots: {len(selected_slots)}",
                "They can still edit their choices until everyone agrees on a final confirmed slot."
                if action == "save"
                else "Their choices are final unless they return and reset or edit them later.",
            ]
        )
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = MAIL_FROM
    recipients = participant_notification_recipients(actor_participant)
    message["To"] = ", ".join(recipients)
    message.set_content("\n".join(body_lines))

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20) as smtp:
        if SMTP_USE_TLS:
            smtp.starttls()
        if SMTP_USERNAME:
            smtp.login(SMTP_USERNAME, SMTP_PASSWORD)
        smtp.send_message(message, to_addrs=recipients)


def reset_all_data() -> None:
    db = get_db()
    db.execute("DELETE FROM availability")
    db.execute("DELETE FROM participant_days")
    db.execute("DELETE FROM notifications")
    db.execute("UPDATE participants SET confirmed_at = NULL")
    db.commit()


def notify_on_new_matches() -> None:
    for slot_key in sorted(fully_matched_slots()):
        if notification_already_sent(slot_key):
            continue
        send_owner_email(slot_key)
        remember_notification(slot_key)


@app.route("/")
def index():
    slot_views_by_date = build_slots_by_date()
    availability = grouped_availability()
    selected_days = grouped_days()
    profiles = participant_profiles()
    confirmed = confirmed_participants()
    matched_slots = fully_matched_slots()
    day_completion_count = {
        day_key_for(target_date): sum(
            day_key_for(target_date) in selected_days[participant_key]
            for participant_key in PARTICIPANTS
        )
        for target_date in allowed_dates()
    }
    completion_count = {
        slot.slot_key: sum(slot.slot_key in availability[key] for key in PARTICIPANTS)
        for slot_views in slot_views_by_date.values()
        for slot in slot_views
    }
    return render_template(
        "index.html",
        participants=PARTICIPANTS,
        profiles=profiles,
        confirmed=confirmed,
        allowed_dates=allowed_dates(),
        selected_days=selected_days,
        day_completion_count=day_completion_count,
        slot_views_by_date=slot_views_by_date,
        matched_slots=matched_slots,
        completion_count=completion_count,
    )


@app.route("/participant/<participant>/profile", methods=["POST"])
def participant_profile(participant: str):
    participant_details = PARTICIPANTS.get(participant)
    if participant_details is None:
        flash("Unknown participant.")
        return redirect(url_for("index"))

    first_name = request.form.get("first_name", "").strip()
    email = request.form.get("email", "").strip()
    update_participant_profile(participant, first_name, email)
    flash(f"{participant_details['label']} profile saved.")
    return redirect(url_for("index"))


@app.route("/reset-all", methods=["POST"])
def reset_all():
    reset_all_data()
    flash("All participant day choices, time slots, confirmations, and sent-match records were reset.")
    return redirect(url_for("index"))


@app.route("/participant/<participant>", methods=["GET", "POST"])
def participant_view(participant: str):
    participant_details = PARTICIPANTS.get(participant)
    if participant_details is None:
        flash("Unknown participant.")
        return redirect(url_for("index"))

    slots_by_date = build_slots_by_date()
    allowed_day_keys = {day_key_for(target_date) for target_date in allowed_dates()}
    availability = grouped_availability()
    profiles = participant_profiles()
    profile = profiles[participant]
    selected_days = selected_days_for(participant)
    step = request.args.get("step", "days")
    if step not in {"days", "times"}:
        step = "days"
    if step == "times" and not selected_days:
        step = "days"
    completion_count = {
        slot.slot_key: sum(slot.slot_key in availability[key] for key in PARTICIPANTS)
        for slot_views in slots_by_date.values()
        for slot in slot_views
    }

    if request.method == "POST":
        action = request.form.get("action", "save")
        first_name = request.form.get("first_name", "").strip()
        email = request.form.get("email", "").strip()

        if action in {"save", "confirm"} and (not first_name or not email):
            flash("Please enter both your first name and email address before saving.")
            return redirect(url_for("participant_view", participant=participant))

        update_participant_profile(participant, first_name, email)

        if action == "reset":
            save_selected_days(participant, [])
            save_availability(participant, [])
            set_participant_confirmed(participant, False)
            try:
                send_participant_update_email(participant, "reset")
                flash("Your selections were reset. Everyone was notified.")
            except Exception as exc:
                flash(f"Your selections were reset, but the email notification failed: {exc}")
            return redirect(url_for("participant_view", participant=participant, step="days"))

        submitted_days = {
            day_key for day_key in request.form.getlist("day_keys") if day_key in allowed_day_keys
        }
        if action == "save_days":
            if not submitted_days:
                flash("Please choose at least one available day before continuing.")
                return redirect(url_for("participant_view", participant=participant, step="days"))
            existing_slots = selected_slots_for(participant)
            valid_slot_keys = {
                slot.slot_key
                for day_key, slot_views in slots_by_date.items()
                if day_key in submitted_days
                for slot in slot_views
            }
            save_selected_days(participant, sorted(submitted_days))
            save_availability(participant, sorted(existing_slots & valid_slot_keys))
            set_participant_confirmed(participant, False)
            flash("Days saved. Now choose your time slots.")
            return redirect(url_for("participant_view", participant=participant, step="times"))

        if not submitted_days:
            flash("Please complete step 1 and choose at least one day first.")
            return redirect(url_for("participant_view", participant=participant, step="days"))

        submitted_slots = {
            slot_key for slot_key in request.form.getlist("slot_keys") if slot_key
        }
        valid_slot_keys = {
            slot.slot_key
            for day_key, slot_views in slots_by_date.items()
            if day_key in submitted_days
            for slot in slot_views
        }
        chosen_slots = sorted(submitted_slots & valid_slot_keys)
        save_selected_days(participant, sorted(submitted_days))
        save_availability(participant, chosen_slots)

        is_confirming = action == "confirm"
        if is_confirming and not chosen_slots:
            set_participant_confirmed(participant, False)
            flash("Choose at least one time slot before final confirming.")
            return redirect(url_for("participant_view", participant=participant, step="times"))
        set_participant_confirmed(participant, is_confirming and bool(chosen_slots))
        try:
            send_participant_update_email(participant, action)
            notify_on_new_matches()
            if is_confirming:
                flash("Your final selections have been confirmed and everyone was notified.")
            else:
                flash("Your draft availability has been saved and everyone was notified.")
        except Exception as exc:
            flash(f"Availability saved, but email notification failed: {exc}")
        return redirect(url_for("participant_view", participant=participant, step="times"))

    return render_template(
        "participant.html",
        participant=participant,
        participant_details=participant_details,
        participants=PARTICIPANTS,
        profile=profile,
        allowed_dates=allowed_dates(),
        slots_by_date=slots_by_date,
        completion_count=completion_count,
        selected_days=selected_days,
        selected_slots=selected_slots_for(participant),
        step=step,
    )


if __name__ == "__main__":
    init_db()
    normalize_participant_state()
    app.run(host=APP_HOST, port=APP_PORT, debug=False, use_reloader=False)
