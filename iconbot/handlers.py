"""Telegram side: menus, buttons and typed replies. Rules live in the other modules."""

import asyncio
import logging
import os
from datetime import date, datetime
from html import escape
from pathlib import Path
from urllib.parse import quote_plus

from telegram import (InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, LinkPreviewOptions,
                      ReplyKeyboardMarkup, ReplyKeyboardRemove, Update)
from telegram.constants import ParseMode
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          Defaults, MessageHandler, filters)

from . import attendance, outbox, points, roles, schedule
from .roles import Denied, can, require

log = logging.getLogger(__name__)
BOOKINGS_PER_PAGE = 5
BACK = ("🔙 Back to Main Menu", "menu")
ACCESS_DENIED = "❌ Access denied. Please log in first: press /start."


def kb(*rows) -> InlineKeyboardMarkup:
    """kb([("Label", "callback")], ...). A value starting with http becomes a link button."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(text, url=data) if data.startswith("http") else
         InlineKeyboardButton(text, callback_data=data) for text, data in row]
        for row in rows if row
    ])


def subclan_buttons(conn, prefix: str) -> list[list[tuple[str, str]]]:
    """One button per subclan, four to a row: clan subclans (D1, D2 ...) first, then staff groups."""
    names = sorted(roles.subclans(conn), key=lambda s: (not s[-1:].isdigit(), s))
    return [[(n, f"{prefix}:{n}") for n in names[i:i + 4]] for i in range(0, len(names), 4)]


def day_label(iso: str) -> str:
    """'2024-08-12' -> 'Mon 12 Aug'. Imported sheets can hold odd dates, so those are shown as they are."""
    try:
        day = date.fromisoformat(iso)
    except ValueError:
        return iso
    return f"{day:%a} {day.day} {day:%b}"


def month_label(month: str) -> str:
    try:
        return f"{datetime.strptime(month, '%Y-%m'):%B %Y}"
    except ValueError:
        return month


async def say(update: Update, text: str, markup=None):
    """Reply in the same chat. Long texts are split by line to fit Telegram's 4096-character limit."""
    chunks, current = [], ""
    for line in text.split("\n"):
        if current and len(current) + len(line) + 1 > 4000:
            chunks.append(current)
            current = ""
        current = f"{current}\n{line}" if current else line
    chunks.append(current)
    for chunk in chunks[:-1]:
        await update.effective_message.reply_text(chunk)
    return await update.effective_message.reply_text(chunks[-1], reply_markup=markup)


def db(context: ContextTypes.DEFAULT_TYPE):
    return context.bot_data["conn"]


def camp(context: ContextTypes.DEFAULT_TYPE) -> dict:
    return context.bot_data["camp"]


def asset(context, name: str) -> str | None:
    path = os.path.join(context.bot_data["assets_dir"], name)
    return path if os.path.isfile(path) else None


# --- menus ------------------------------------------------------------------

def main_menu(person, food_url: str) -> InlineKeyboardMarkup:
    rows = []
    if can(person, "bookings"):
        rows.append([("📚 View Bookings", "bk")])
    if can(person, "strength"):
        rows.append([("💪 Camp Strength", "str")])
    if can(person, "attendance"):
        rows.append([("✍️ Attendance", "att")])
    if can(person, "booklet"):
        rows.append([("📖 Booklet", "booklet")])
    pair = [b for b, perm in ((("👾 Points Matters", "pts"), "points_view"),
                              (("📅 View Schedule", "sch"), "schedule")) if can(person, perm)]
    if pair:
        rows.append(pair)
    if can(person, "broadcast"):
        rows.append([("📢 Broadcast", "bcast")])
    rows += [
        [("📞 Important Contacts", "contacts")],
        [("☀️ Sentosa Guide", "sentosa")],
        [("❤️ SMU ICON Clubs", "clubs"), ("🔗 Essential Links", "links")],
        [("🍽 Food in SMU", food_url), ("🗺️ Campus Map", "map")],
        [("🚪 Log Out", "logout")],
    ]
    return kb(*rows)


async def show_menu(update, context, person):
    group = "" if person["subclan"] == person["role"] else f" · {escape(person['subclan'])}"
    await say(update, f"🤩 <b>Main menu</b>\n{escape(person['name'])} · {escape(person['role'])}{group}\n\n"
                      "What would you like to do?", main_menu(person, camp(context)["food_url"]))


async def show_login(update, context):
    await say(update, "👋 <b>Welcome to the ICON Camp bot</b>\nLog in with your Telegram account to see your menu.", kb([("🔐 Login", "login")], [("🔰 Clans", "clans")]))


def attendance_menu(person) -> InlineKeyboardMarkup:
    rows = [[("📝 Registration", "att:registration")]] if can(person, "register") else []
    rows += [[("⏰ Late Sign In", "att:late_sign_in")], [("🏃 Early Check Out", "att:early_check_out")], [BACK]]
    return kb(*rows)


def points_menu(person) -> InlineKeyboardMarkup:
    rows = [[("📊 Retrieve Day 3 Credits", "pts:view:credits")],
            [("📊 Retrieve Cumulative Subclan Points", "pts:view:points")]]
    if can(person, "score"):
        rows += [[("➕ Add Points", "pts:add:points"), ("➕ Add Day 3 Credits", "pts:add:credits")],
                 [("🧾 Points History", "pts:history")]]
    return kb(*rows, [BACK])


# --- commands -----------------------------------------------------------------

async def cmd_start(update: Update, context):
    roles.clear_state(db(context), update.effective_user.id)
    await show_login(update, context)


async def cmd_main_menu(update: Update, context):
    person = roles.by_telegram_id(db(context), update.effective_user.id)
    if person is None:
        await say(update, ACCESS_DENIED)
    else:
        roles.clear_state(db(context), update.effective_user.id)
        await show_menu(update, context, person)


async def cmd_cancel(update: Update, context):
    roles.clear_state(db(context), update.effective_user.id)
    await say(update, "Cancelled. Press /main_menu to continue.", ReplyKeyboardRemove())


# --- buttons ----------------------------------------------------------------

async def on_button(update: Update, context):
    query = update.callback_query
    await query.answer()
    conn, user, data = db(context), query.from_user, query.data or ""
    action, _, arg = data.partition(":")
    pending = roles.get_state(conn, user.id)
    roles.clear_state(conn, user.id)  # any button press cancels what the chat was typing

    # Buttons that work before logging in.
    if action == "login":
        person = roles.login(conn, user.id, user.username)
        return await say(update, f"Greetings, {escape(person['name'])}.\n\n{escape(camp(context)['storyline'])}",
                         kb([("🔥 Begin Your Adventure Now 🔥", "begin")]))
    if action == "login_menu":
        return await show_login(update, context)
    if action == "clans":
        return await say(update, "🔰 <b>Clans</b>\nWhich clan do you want to meet?",
                         kb(*[[(c.title(), f"clan:{c}")] for c in camp(context)["clans"].values()],
                            [("🔙 Back to Login Menu", "login_menu")]))
    if action == "clan":
        back = kb([("🔙 Back to Clans", "clans")])
        image = camp(context)["assets"]["clan_images"].get(arg)
        path = image and asset(context, image)
        if not path:
            return await say(update, "❌ This clan's picture is not available yet.", back)
        with open(path, "rb") as f:
            return await update.effective_message.reply_photo(f, caption=f"Welcome to Clan {escape(arg.title())}!",
                                                              reply_markup=back)

    person = roles.by_telegram_id(conn, user.id)
    if person is None:
        return await say(update, ACCESS_DENIED)
    route = BUTTONS.get(action)
    if route is None:
        return await say(update, "❌ Invalid option. Press /start to log in.")
    await route(update, context, person, arg, pending)


async def b_menu(update, context, person, arg, pending):
    await show_menu(update, context, person)


async def b_begin(update, context, person, arg, pending):
    name = escape(person["name"])
    if person["role"] == "Freshmen":
        text = (f"Welcome to the Island Of Chronosia, Adventurer {name}! We hope that these 3 days of "
                "ICON Camp will kick start your University life at SMU :D")
    else:
        text = (f"Welcome back, {name}. Your role in ICON CAMP is {escape(person['role'])}.\n"
                "Please select a corresponding action to continue.")
    await say(update, text)
    await show_menu(update, context, person)


async def b_logout(update, context, person, arg, pending):
    roles.logout(db(context), update.effective_user.id)
    await say(update, "👋 You have been logged out. Have a good day!")
    await show_login(update, context)


PROMPTS = {
    "registration": ("register", "📝 Send the student IDs to register, separated by spaces.\n"
                                 "Each is 8 digits and starts with 0.\n\nExample: 01234567 01234568"),
    "late_sign_in": ("attendance", "⏰ Send the student IDs to sign in late, separated by spaces.\n"
                                   "Each is 8 digits and starts with 0.\n\nExample: 01234567 01234568"),
    "early_check_out": ("attendance", "🏃 Send the details like this:\n"
                                      "<b>Student ID, Expected Return Date and Time, Reason</b>\n"
                                      "(Write 'Not coming back' for the return time if they are not returning.)\n\n"
                                      "Example: 01234567, 12/8 5:30 PM, Tuition"),
}


async def b_attendance(update, context, person, arg, pending):
    require(person, "attendance")
    if not arg:
        return await say(update, "✍️ <b>Attendance</b>\nWhat would you like to do?", attendance_menu(person))
    if arg not in PROMPTS:
        raise Denied("❌ Invalid option.")
    permission, prompt = PROMPTS[arg]
    require(person, permission)
    roles.set_state(db(context), person["telegram_id"], arg)
    await say(update, prompt, kb([("🔙 Back to Attendance Menu", "att")]))


async def b_points(update, context, person, arg, pending):
    require(person, "points_view")
    conn = db(context)
    kind, _, rest = arg.partition(":")
    currency, _, subclan = rest.partition(":")
    if not kind:
        return await say(update, "👾 <b>Points Matters</b>", points_menu(person))
    if kind == "view" and currency in points.CURRENCIES:
        if person["role"] == "Facilitator":  # facilitators see their own subclan straight away
            subclan = person["subclan"]
        if subclan:
            return await send_points(update, conn, person, subclan, currency)
        roles.set_state(conn, person["telegram_id"], f"view:{currency}")  # typing the name works too
        return await say(update, "Which subclan do you want to check?",
                         kb(*subclan_buttons(conn, f"pts:view:{currency}"), [("🔙 Back to Points Menu", "pts")]))
    if kind == "add" and currency in points.CURRENCIES:
        require(person, "score")
        roles.set_state(conn, person["telegram_id"], f"score:{currency}")
        return await say(update, f"Send <b>SUBCLAN AMOUNT reason</b> to add {points.CURRENCIES[currency]}.\n"
                                 "Example: D1 +50 Won station 3 (use a minus sign to deduct).",
                         kb([("🔙 Back to Points Menu", "pts")]))
    if kind == "history":
        require(person, "score")
        if rest:
            return await send_history(update, conn, person, rest)
        roles.set_state(conn, person["telegram_id"], "history")
        return await say(update, "Which subclan's points history do you want to see?",
                         kb(*subclan_buttons(conn, "pts:history"), [("🔙 Back to Points Menu", "pts")]))
    raise Denied("❌ Invalid option.")


async def send_points(update, conn, person, subclan, currency):
    amount = points.view(conn, person, subclan, currency)
    await say(update, f"🏆 {escape(subclan.upper())} has {amount} {points.CURRENCIES[currency]}.",
              kb([("🔙 Back to Points Menu", "pts")]))


async def send_history(update, conn, person, subclan):
    rows = points.history(conn, person, subclan)
    lines = [f"🧾 <b>Latest entries for {escape(subclan.upper())}</b>\n"]
    for r in rows:
        undone = f" (undone by #{r['undone_by']})" if r["undone_by"] else ""
        lines.append(f"#{r['id']} · {day_label(r['at'][:10])} {r['at'][11:16]}\n"
                     f"<b>{r['delta']:+d}</b> {points.CURRENCIES[r['currency']]} – {escape(r['reason'])} – "
                     f"{escape(r['scorer_name'])}{undone}\n")
    if not rows:
        lines.append("No entries yet.")
    await say(update, "\n".join(lines).strip(), kb([("🔙 Back to Points Menu", "pts")]))


async def b_undo(update, context, person, arg, pending):
    if not arg.isdigit():
        raise Denied("❌ Invalid option.")
    subclan, currency, new_total = points.undo(db(context), person, int(arg))
    await say(update, f"↩️ Entry #{arg} undone. {escape(subclan)} now has {new_total} {points.CURRENCIES[currency]}.",
              kb([("🔙 Back to Points Menu", "pts")]))


async def b_schedule(update, context, person, arg, pending):
    require(person, "schedule")
    conn = db(context)
    days = schedule.days(conn)
    if not arg:
        if not days:
            return await say(update, "No timetable has been loaded yet.", kb([BACK]))
        return await say(update, "📅 <b>Schedule</b>\nWhich day?",
                         kb(*[[(f"⏳ {escape(d)}", f"sch:{i}")] for i, d in enumerate(days)], [BACK]))
    index, _, subclan = arg.partition(":")
    if not index.isdigit() or int(index) >= len(days):
        raise Denied("❌ That day is no longer in the timetable.")
    day = days[int(index)]
    if person["role"] == "Facilitator":
        subclan = person["subclan"]
    if subclan:
        return await send_schedule(update, conn, person, day, subclan)
    roles.set_state(conn, person["telegram_id"], "schedule", day)  # typing the name works too
    await say(update, "Which subclan's schedule do you want to check?",
              kb(*subclan_buttons(conn, f"sch:{index}"), [("🔙 Back to Schedule Menu", "sch")]))


async def send_schedule(update, conn, person, day, subclan):
    items = schedule.for_subclan(conn, person, day, subclan)
    lines = [f"📅 <b>{escape(day)} · {escape(subclan.upper())}</b>\n"]
    for item in items:
        place = f" @ {escape(item['location'])}" if item["location"] else ""
        lines.append(f"<b>{schedule.parse_local(item['starts_at']):%H:%M}</b>  {escape(item['title'])}{place}")
    if not items:
        lines.append("Nothing scheduled.")
    await say(update, "\n".join(lines), kb([("🔙 Back to Schedule Menu", "sch")]))


async def b_strength(update, context, person, arg, pending):
    groups = attendance.strength(db(context), person, camp(context)["clans"])
    def line(sub, present, total):
        return f"{escape(sub)}: {present} / {total}" + (" ✅ (FULL)" if present == total else "")
    parts = ["🏆 <b>Subclan Strength Summary</b> 🏆\n", *[line(*g) for g in groups.pop("STAFF")], ""]
    for clan, subs in groups.items():
        present, total = sum(s[1] for s in subs), sum(s[2] for s in subs)
        parts.append(f"<b>{escape(clan)} ( {present} / {total} )</b>:")
        parts += [line(*s) for s in subs] + [""]
    await say(update, "\n".join(parts).strip(), kb([BACK]))


async def b_bookings(update, context, person, arg, pending):
    conn = db(context)
    kind, _, rest = arg.partition(":")
    if not kind:
        months = schedule.booking_months(conn, person)
        return await say(update, "📅 <b>Booking Months</b> 📅" + ("" if months else "\n\nNo confirmed bookings."),
                         kb(*[[(month_label(m), f"bk:m:{m}")] for m in months], [BACK]))
    if kind == "m":
        dates = schedule.booking_dates(conn, person, rest)
        return await say(update, f"📅 <b>Booking Dates for {escape(month_label(rest))}</b> 📅",
                         kb(*[[(day_label(d), f"bk:d:{d}")] for d in dates], [("🔙 Back to Months", "bk")]))
    if kind == "d":
        types = schedule.booking_types(conn, person, rest)
        return await say(update, f"📅 <b>Facility Types for {escape(day_label(rest))}</b> 📅",
                         kb(*[[(t, f"bk:t:{rest}:{i}:1")] for i, t in enumerate(types)],
                            [("🔙 Back to Dates", f"bk:m:{rest[:7]}")]))
    if kind == "t":
        date, _, tail = rest.partition(":")
        index, _, page = tail.partition(":")
        types = schedule.booking_types(conn, person, date)
        if not (index.isdigit() and page.isdigit() and int(index) < len(types) and int(page) >= 1):
            raise Denied("❌ Those bookings have changed. Please start again from View Bookings.")
        ftype, page = types[int(index)], int(page)
        rows = schedule.bookings_on(conn, person, date, ftype)
        shown = rows[(page - 1) * BOOKINGS_PER_PAGE: page * BOOKINGS_PER_PAGE]
        pages = -(-len(rows) // BOOKINGS_PER_PAGE)
        text = [f"📅 <b>Bookings for {escape(ftype)} on {escape(day_label(date))}</b> 📅\n"]
        for b in shown:
            text.append(f"<b>Facility</b>: {escape(b['facility'])}\n<b>Time</b>: {escape(b['start_time'])} – "
                        f"{escape(b['end_time'])}\n<b>Reference</b>: {escape(b['reference'])}\n")
        nav = []
        if page > 1:
            nav.append(("⬅️ Previous", f"bk:t:{date}:{index}:{page - 1}"))
        if page * BOOKINGS_PER_PAGE < len(rows):
            nav.append(("➡️ Next", f"bk:t:{date}:{index}:{page + 1}"))
        if pages > 1:
            text.append(f"Page {page} of {pages}")
        return await say(update, "\n".join(text), kb(nav, [("🔙 Back to Facility Types", f"bk:d:{date}")]))
    raise Denied("❌ Invalid option.")


async def send_file(update, context, name: str | None, missing: str, photo=False):
    path = name and asset(context, name)
    if not path:
        return await say(update, missing, kb([BACK]))
    with open(path, "rb") as f:
        if photo:
            return await update.effective_message.reply_photo(f, reply_markup=kb([BACK]))
        await update.effective_message.reply_document(f, filename=os.path.basename(path), reply_markup=kb([BACK]))


async def b_booklet(update, context, person, arg, pending):
    require(person, "booklet")
    key = "facilitator_booklet" if person["role"] == "Facilitator" else "freshmen_booklet"
    await send_file(update, context, camp(context)["assets"].get(key), "❌ Booklet not available yet.")


async def b_contacts(update, context, person, arg, pending):
    positions = roles.contact_positions(db(context))
    if not arg:
        return await say(update, "📞 <b>Choose A Position To Contact:</b>" + ("" if positions else "\n\nNo contacts yet."),
                         kb(*[[(p, f"contacts:{i}")] for i, p in enumerate(positions)], [BACK]))
    if not arg.isdigit() or int(arg) >= len(positions):
        raise Denied("❌ That position is no longer listed.")
    position = positions[int(arg)]
    people = roles.contacts_for(db(context), position)
    lines = [f"{escape(c['name'])} ({escape(c['position'])}): {escape(c['telegram'])}" for c in people]
    await say(update, f"📞 <b>Contacts for {escape(position)}</b>:\n\n" + "\n".join(lines),
              kb([("🔙 Back to Contact List", "contacts")]))


async def b_sentosa(update, context, person, arg, pending):
    dests = camp(context)["destinations"]
    await say(update, "☀️ <b>Sentosa Guide</b>",
              kb([("🗺️ Fort Siloso Map", "siloso")], *[[(f"📍 {d['label']}", f"dir:{d['key']}")] for d in dests],
                 [BACK]))


async def b_directions(update, context, person, arg, pending):
    if arg not in {d["key"] for d in camp(context)["destinations"]}:
        raise Denied("❌ Invalid option.")
    roles.set_state(db(context), person["telegram_id"], "dir", arg)
    await say(update, "Tap the button below to share your location, and I will open the directions.",
              ReplyKeyboardMarkup([[KeyboardButton("📍 Share Location", request_location=True)]],
                                  resize_keyboard=True, one_time_keyboard=True))


async def b_siloso(update, context, person, arg, pending):
    await send_file(update, context, camp(context)["assets"].get("fort_siloso_map"), "❌ Fort Siloso Map not available yet.")


async def b_map(update, context, person, arg, pending):
    await send_file(update, context, camp(context)["assets"].get("campus_map"), "❌ Campus map not available yet.", photo=True)


async def b_clubs(update, context, person, arg, pending):
    await say(update, "❤️ <b>Select A Club To View</b>",
              kb(*[[(c["name"], c["url"])] for c in camp(context)["clubs"]], [BACK]))


async def b_links(update, context, person, arg, pending):
    links = "\n".join(f'<a href="{escape(l["url"])}">{escape(l["name"])}</a>' for l in camp(context)["links"])
    await update.effective_message.reply_text(f"🔗 <b>Essential Links</b> 🔗\n\n{links}", reply_markup=kb([BACK]),
                                              link_preview_options=LinkPreviewOptions(is_disabled=True))


async def b_broadcast(update, context, person, arg, pending):
    require(person, "broadcast")
    conn = db(context)
    if arg == "send":
        if not pending or pending["action"] != "broadcast_confirm":
            raise Denied("❌ Nothing to send. Press Broadcast to write a message first.")
        queued = outbox.queue_broadcast(conn, person, pending["payload"])
        return await say(update, f"📢 Queued for {queued} people. Messages go out at a safe pace.", kb([BACK]))
    roles.set_state(conn, person["telegram_id"], "broadcast")
    await say(update, f"Type the message to send to everyone who has logged in ({outbox.audience_size(conn)} people).",
              kb([BACK]))


BUTTONS = {
    "menu": b_menu, "begin": b_begin, "logout": b_logout, "att": b_attendance, "pts": b_points,
    "undo": b_undo, "sch": b_schedule, "str": b_strength, "bk": b_bookings, "booklet": b_booklet,
    "contacts": b_contacts, "sentosa": b_sentosa, "dir": b_directions, "siloso": b_siloso,
    "map": b_map, "clubs": b_clubs, "links": b_links, "bcast": b_broadcast,
}


# --- typed text and locations ---------------------------------------------------

async def on_text(update: Update, context):
    conn, user = db(context), update.effective_user
    person = roles.by_telegram_id(conn, user.id)
    if person is None:
        return await say(update, ACCESS_DENIED)
    state = roles.get_state(conn, user.id)
    if state is None:
        return await say(update, "🔹 I did not expect a message just now. Pick an action from the menu: /main_menu")
    action, payload = state["action"], state["payload"]
    text = update.effective_message.text.strip()
    kind, _, currency = action.partition(":")
    # Each rule below re-checks the person's role; a Denied error keeps the state so they can retry.

    if action == "registration":
        added, dupes = attendance.register(conn, person, text)
        lines = ["✅ The following ID(s) and name(s) have been recorded successfully:\n"] if added else []
        lines += [f"{sid} - {escape(name)}" for sid, name in added]
        if dupes:
            lines.append("\n⚠️ Already registered (not recorded again):\n" + "\n".join(dupes))
        reply = "\n".join(lines)
    elif action == "late_sign_in":
        done = attendance.late_sign_in(conn, person, text)
        reply = "\n".join(f"✅ {sid} {escape(name)} has successfully checked into camp." for sid, name in done)
        reply += "\n\nGo forth and seize the day, fellow adventurers!"
    elif action == "early_check_out":
        sid, name = attendance.early_check_out(conn, person, text)
        reply = (f"✅ {sid} {escape(name)} has successfully checked out of camp early.\n\n"
                 "Please don't forget to ask your freshie to rest up!")
    elif kind == "view":
        await send_points(update, conn, person, text, currency)
        return roles.clear_state(conn, user.id)
    elif kind == "score":
        source = f"{update.effective_chat.id}:{update.effective_message.message_id}"
        entry, subclan, delta, new_total = points.add(conn, person, text, currency, source)
        roles.clear_state(conn, user.id)
        return await say(update, f"✅ #{entry}: {delta:+d} {points.CURRENCIES[currency]} to {escape(subclan)}. "
                                 f"New total: {new_total}.",
                         kb([("↩️ Undo", f"undo:{entry}"), ("➕ Add more", f"pts:add:{currency}")],
                            [("🔙 Back to Points Menu", "pts")]))
    elif action == "history":
        await send_history(update, conn, person, text)
        return roles.clear_state(conn, user.id)
    elif action == "schedule":
        await send_schedule(update, conn, person, payload, text)
        return roles.clear_state(conn, user.id)
    elif action == "broadcast":
        require(person, "broadcast")
        if len(text) > 3500:
            raise Denied("❌ Please keep a broadcast under 3500 characters.")
        roles.set_state(conn, user.id, "broadcast_confirm", text)
        return await say(update, f"Send this to {outbox.audience_size(conn)} people?\n\n{escape(text)}",
                         kb([("📢 Send", "bcast:send"), ("✖️ Cancel", "menu")]))
    elif action == "dir":
        return await say(update, "Please share your location using the 📍 Share Location button, or press /cancel.")
    else:
        roles.clear_state(conn, user.id)
        return await say(update, "🔹 I did not expect a message just now. Pick an action from the menu: /main_menu")

    # Attendance actions end here: clear the state and show the attendance menu again.
    roles.clear_state(conn, user.id)
    await say(update, reply)
    await say(update, "✍️ <b>Attendance</b>\nWhat would you like to do?", attendance_menu(person))


async def on_location(update: Update, context):
    conn, user = db(context), update.effective_user
    state = roles.get_state(conn, user.id)
    dest = state and next((d for d in camp(context)["destinations"]
                           if state["action"] == "dir" and d["key"] == state["payload"]), None)
    if not dest:
        return await say(update, "Thanks, but I was not waiting for a location. Pick a place in the Sentosa Guide first: /main_menu", ReplyKeyboardRemove())
    roles.clear_state(conn, user.id)
    loc = update.effective_message.location
    url = (f"https://www.google.com/maps/dir/?api=1&origin={loc.latitude},{loc.longitude}"
           f"&destination={quote_plus(dest['query'])}")
    await say(update, "📍 Got it.", ReplyKeyboardRemove())
    await say(update, f"🗺️ <b>{escape(dest['label'])}</b>", kb([("Open in Google Maps", url)], [BACK]))


async def on_error(update, context):
    error = context.error
    if isinstance(error, Denied):
        text = str(error)
    else:
        log.error("Unhandled error", exc_info=error)
        text = "⚠️ Something went wrong. Please try again, or press /start."
    if isinstance(update, Update) and update.effective_message:
        await update.effective_message.reply_text(text)


# --- background work: reminders, outbox, heartbeat --------------------------------

async def background(app: Application):
    settings, conn = app.bot_data["settings"], app.bot_data["conn"]
    while True:
        try:
            schedule.queue_due_reminders(conn, settings.reminder_lead_minutes)
            await outbox.drain(app.bot, conn, settings.broadcast_rate)
            Path(settings.heartbeat_file).touch()
        except Exception:  # keep the loop alive; the error is logged and retried
            log.exception("Background loop failed")
        await asyncio.sleep(5)


async def _start_background(app: Application):
    # Fills Telegram's own menu button beside the typing box.
    await app.bot.set_my_commands([("main_menu", "Show the main menu"), ("cancel", "Stop what I was typing"),
                                   ("start", "Log in or switch account")])
    app.bot_data["background"] = asyncio.create_task(background(app))


async def _stop_background(app: Application):
    task = app.bot_data.get("background")
    if task:
        task.cancel()


def build_application(settings, conn, camp_content: dict, request=None, run_background=True) -> Application:
    builder = Application.builder().token(settings.bot_token).defaults(Defaults(parse_mode=ParseMode.HTML))
    if request is not None:  # tests pass a fake Telegram transport here
        builder = builder.request(request).get_updates_request(request)
    if run_background:
        builder = builder.post_init(_start_background).post_stop(_stop_background)
    app = builder.build()
    app.bot_data.update(conn=conn, camp=camp_content, settings=settings, assets_dir=settings.assets_dir)
    private = filters.ChatType.PRIVATE  # the bot only talks one-to-one, never in group chats
    app.add_handler(CommandHandler("start", cmd_start, filters=private))
    app.add_handler(CommandHandler("main_menu", cmd_main_menu, filters=private))
    app.add_handler(CommandHandler("cancel", cmd_cancel, filters=private))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(private & filters.LOCATION, on_location))
    app.add_handler(MessageHandler(private & filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_error)
    return app
