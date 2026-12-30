"""TARGS CODE - start file.  Run:  python main.py"""
import os
import asyncio
import ctypes
import logging
from telegram import Update, BotCommand, BotCommandScopeChat
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ChatJoinRequestHandler, PreCheckoutQueryHandler, ChatMemberHandler, TypeHandler, ApplicationHandlerStop, filters
from telegram.request import HTTPXRequest
from telegram.error import BadRequest, Conflict, NetworkError, TelegramError
from targs import database
from targs import interface
from targs import hosting_engine
from targs import command_center
from targs import care_center
from targs import cloud_vault
from targs import order_desk
from targs import live_console
from targs import link_gateway

live_console.install()
log = logging.getLogger("targs_code_bot")


async def error_handler(update, context):
    if isinstance(context.error, Conflict):
        log.error("Another copy of this bot is running with the same token. Stop the other one.")
        return
    if isinstance(context.error, NetworkError) and not isinstance(context.error, BadRequest):
        log.warning("network: %s", context.error)
        return
    log.error("unhandled error", exc_info=context.error)
    await care_center.report_error(context.bot, context.error)
    if is_business(update):
        return  # never send bot error texts to the admin's contacts
    message = getattr(update, "effective_message", None)
    chat = getattr(update, "effective_chat", None)
    if message and chat and chat.type == "private":
        await interface.push(context.bot, chat.id, "⚠️ Something went wrong. Please try again, or send /cancel")


async def autosave_job(context):
    path = database.rotating_backup()
    if path:
        log.info("backup: %s", path)


def harden():
    """Stop other processes of the same user from reading this bot's memory (Linux and Android)."""
    try:
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE = 0
    except (OSError, AttributeError):
        pass


def is_business(update):
    return any(getattr(update, name, None) for name in
               ("business_connection", "business_message", "edited_business_message", "deleted_business_messages"))


async def business(update, context):
    """Messages from the admin's own chats go only to Auto Reply, never to the bot's menus."""
    if not is_business(update):
        return
    try:
        await care_center.intercept(update, context)
    except Exception as e:  # even after an error these messages must not reach the normal handlers
        log.error("auto reply", exc_info=e)
        await care_center.report_error(context.bot, e)
    raise ApplicationHandlerStop


async def set_commands(bot):
    """The command menu next to the message box: admins see their extra commands."""
    try:
        await bot.set_my_commands([BotCommand(c, d) for c, d in interface.USER_COMMANDS])
        for admin in database.ADMIN_IDS:
            try:
                await bot.set_my_commands([BotCommand(c, d) for c, d in interface.ADMIN_COMMANDS + interface.USER_COMMANDS],
                                          scope=BotCommandScopeChat(admin))
            except BadRequest:
                pass  # this admin has not opened the bot yet
    except TelegramError as e:
        log.warning("set commands: %s", e)


async def post_init(app):
    app.bot_data["heartbeat"] = asyncio.get_running_loop().create_task(care_center.heartbeat())
    care_center.start_watchdog(lambda: (hosting_engine.shutdown_all(), hosting_engine.shutdown()))
    if database.RECOVERED:
        for admin in database.ADMIN_IDS:
            await interface.push(app.bot, admin, "♻️ The database was damaged or missing and was restored from a backup.")
    hosting_engine.migrate()
    database.rotating_backup()  # there is a good copy from the first minute
    hosting_engine.on_address = lambda: hosting_engine.address_changed(app.bot)
    hosting_engine.on_permanent = lambda slug: hosting_engine.permanent_ready(app.bot, slug)
    await hosting_engine.start_server()  # public links for premium projects; also the health check port
    log.info("premium emoji loaded: %d", interface.load_emoji_map())
    await set_commands(app.bot)
    app.create_task(hosting_engine.reconcile_on_startup(app.bot))  # in background so the bot answers at once
    app.create_task(hosting_engine.relaunch(app))
    app.bot_data["cloud"] = asyncio.get_running_loop().create_task(cloud_vault.cloud_loop(app))
    app.create_task(order_desk.check_admins(app.bot))
    live_console.labels(interface.ALL_LABELS)
    live_console.block(banner())
    app.bot_data["status"] = asyncio.get_running_loop().create_task(
        live_console.status_loop(app.bot, lambda: cloud_vault.CLOUD["state"]))


def banner():
    waiting = len(order_desk.waiting())
    return [(f"{database.VERSION} is running", "Ctrl+C to stop"),
            (f"admins: {len(database.ADMIN_IDS)}", f"users {len(database.DB['users'])}, files {len(database.DB['files'])}"),
            (f"sandbox: {hosting_engine.SANDBOX}",
             "hosted code is not isolated: read it before you approve" if hosting_engine.SANDBOX == "none" else "hosted code is isolated"),
            (f"Firebase: {'set up' if cloud_vault.cloud_configured() else 'not set up'}",
             ('private mode (key found)' if cloud_vault.has_key() else 'no key: encrypted backup if rules are open')
             if cloud_vault.cloud_configured() else None),
            (f"permanent links: {'on' if link_gateway.token() else 'off'}",
             None if link_gateway.token() else 'set CF_API_TOKEN in .env'),
            (f"payments waiting: {waiting}", "open Admin Panel > Orders" if waiting else "nothing to approve")] + old_files()


def old_files():
    """A reminder when the files of the earlier layout are still in the folder."""
    names = ("bot.py", "core.py", "ui.py", "handlers.py", "features.py", "hosting.py", "premium.py", "assistant.py",
             "web.py", "extras.py", "guardian.py", "emoji.json")
    found = [n for n in names if os.path.isfile(os.path.join(database.BASE_DIR, n))]
    return [("old files are still here, delete them", " ".join(found))] if found else []


async def post_shutdown(app):
    for name in ("heartbeat", "cloud", "status"):
        task = app.bot_data.get(name)
        if task:
            task.cancel()
    hosting_engine.shutdown_all()
    hosting_engine.shutdown()
    hosting_engine.stop_server()
    database.flush()


async def group_filter(update, context):
    try:
        await command_center.handle_group_message(update, context)
    except TelegramError as e:
        log.warning("group filter: %s", e)


def build_app():
    request = live_console.TimedRequest(connect_timeout=15, read_timeout=30, write_timeout=60, pool_timeout=15,
                           connection_pool_size=64)
    updates = HTTPXRequest(connect_timeout=15, read_timeout=40, pool_timeout=15, connection_pool_size=4)
    app = (Application.builder().token(database.BOT_TOKEN).request(request).get_updates_request(updates)
           .concurrent_updates(True)
           .application_class(live_console.ConsoleApplication).post_init(post_init).post_shutdown(post_shutdown).build())
    app.add_error_handler(error_handler)
    app.add_handler(TypeHandler(Update, business), group=-5)
    private = filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE

    app.add_handler(CommandHandler("start", command_center.start, filters=filters.UpdateType.MESSAGE))
    for cmd in ["gen", "bulk", "help", "about", "id", "ping", "admin", "emojiid"]:
        app.add_handler(CommandHandler(cmd, command_center.simple_cmd, filters=filters.UpdateType.MESSAGE))
    app.add_handler(CommandHandler("cancel", command_center.cancel_cmd, filters=private))
    app.add_handler(CommandHandler("closeticket", command_center.closeticket_cmd, filters=private))
    app.add_handler(CommandHandler("paysupport", command_center.paysupport_cmd, filters=private))
    app.add_handler(CommandHandler("myorders", command_center.myorders_cmd, filters=private))
    app.add_handler(CommandHandler(["orders", "order"], command_center.orders_cmd, filters=private))
    app.add_handler(CommandHandler("refund", command_center.refund_cmd, filters=private))
    app.add_handler(CommandHandler("assistant", command_center.assistant_cmd, filters=private))
    app.add_handler(CommandHandler("doctor", command_center.doctor_cmd, filters=private))
    app.add_handler(CommandHandler("links", command_center.links_cmd, filters=private))
    app.add_handler(CommandHandler("verify", command_center.verify_cmd, filters=private))
    app.add_handler(CommandHandler("removephone", command_center.removephone_cmd, filters=private))
    app.add_handler(CommandHandler("firebase", command_center.firebase_cmd, filters=private))
    app.add_handler(CommandHandler("report", command_center.report_cmd, filters=private))
    app.add_handler(CommandHandler("groupsettings", command_center.group_settings_cmd, filters=filters.UpdateType.MESSAGE))
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, command_center.welcome_members), group=1)
    app.add_handler(CallbackQueryHandler(command_center.callback))
    app.add_handler(ChatJoinRequestHandler(command_center.on_join_request))
    app.add_handler(PreCheckoutQueryHandler(command_center.precheckout))
    app.add_handler(ChatMemberHandler(command_center.on_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))

    app.add_handler(MessageHandler(filters.ChatType.GROUPS, group_filter), group=-2)
    app.add_handler(MessageHandler(private & ~filters.COMMAND & ~filters.SUCCESSFUL_PAYMENT,
                                   command_center.admin_content_capture), group=-1)
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, command_center.successful_payment))
    app.add_handler(MessageHandler(private & filters.TEXT & ~filters.COMMAND, command_center.text_handler))
    app.add_handler(MessageHandler(private & filters.CONTACT, command_center.contact_handler))
    app.add_handler(MessageHandler(private & ~filters.TEXT & ~filters.COMMAND & ~filters.SUCCESSFUL_PAYMENT
                                   & ~filters.StatusUpdate.ALL, command_center.media_handler))
    app.add_handler(MessageHandler(private & filters.COMMAND, command_center.unknown_cmd))

    jobs = app.job_queue
    if jobs:
        for job, every in ((autosave_job, database.AUTOSAVE_MINUTES * 60), (hosting_engine.billing_job, database.BILLING_TICK_SECONDS),
                           (hosting_engine.health_job, database.HOST_HEALTHCHECK_SECONDS)):
            jobs.run_repeating(job, interval=every, first=every)
        jobs.run_repeating(hosting_engine.tick_job, interval=10, first=10)
        jobs.run_repeating(care_center.backup_job, interval=3600, first=120)
        jobs.run_repeating(order_desk.retry_job, interval=120, first=20)
        jobs.run_repeating(command_center.report_job, interval=1800, first=300)
    else:
        log.warning('JobQueue missing: pip install "python-telegram-bot[job-queue]"')
    return app


def main():
    database.validate_config()
    care_center.single_instance()
    harden()
    if database.DATA_DIR.startswith(("/storage/", "/sdcard")):
        log.warning("The bot is in shared storage: other apps can read .env and the database. Move it to the Termux home folder.")
    app = build_app()
    log.info("%s | %s", database.BRAND, database.VERSION)
    if not database.DOCKER_AVAILABLE:
        log.warning("Docker not available: hosted code is NOT sandboxed. Approve only code you have reviewed.")
    # pending updates are kept so payments made while offline are still credited
    # bootstrap_retries=-1: if Telegram is unreachable at startup, keep trying instead of exiting
    app.run_polling(allowed_updates=Update.ALL_TYPES, timeout=30, drop_pending_updates=False,
                    bootstrap_retries=-1)


if __name__ == "__main__":
    main()
