"""TARGS CODE v16 - entry point.  Run:  python bot.py"""
import asyncio
import ctypes
import logging
from telegram import Update, BotCommand, BotCommandScopeChat
from telegram.ext import (Application, CommandHandler, MessageHandler, CallbackQueryHandler,
                          ChatJoinRequestHandler, PreCheckoutQueryHandler, ChatMemberHandler, TypeHandler,
                          ApplicationHandlerStop, filters)
from telegram.request import HTTPXRequest
from telegram.error import BadRequest, Conflict, NetworkError, TelegramError
import core
import ui
import hosting
import features
import handlers
import premium
import web
import assistant
import guardian

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO lines contain the bot token
log = logging.getLogger("targs_code_bot")


async def error_handler(update, context):
    if isinstance(context.error, Conflict):
        log.error("Another copy of this bot is running with the same token. Stop the other one.")
        return
    if isinstance(context.error, NetworkError) and not isinstance(context.error, BadRequest):
        log.warning("network: %s", context.error)
        return
    log.error("unhandled error", exc_info=context.error)
    await guardian.report_error(context.bot, context.error)
    if is_business(update):
        return  # never send bot error texts to the admin's contacts
    message = getattr(update, "effective_message", None)
    chat = getattr(update, "effective_chat", None)
    if message and chat and chat.type == "private":
        await ui.push(context.bot, chat.id, "⚠️ Something went wrong. Please try again, or send /cancel")


async def autosave_job(context):
    path = core.rotating_backup()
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
        await assistant.intercept(update, context)
    except Exception as e:  # even after an error these messages must not reach the normal handlers
        log.error("auto reply", exc_info=e)
        await guardian.report_error(context.bot, e)
    raise ApplicationHandlerStop


USER_COMMANDS = (("start", "Main menu"), ("help", "Help"), ("id", "My ID"), ("groupsettings", "Group settings (in a group)"),
                 ("cancel", "Cancel current step"), ("ping", "Status"), ("paysupport", "Payment help"))
ADMIN_COMMANDS = (("admin", "Admin panel"), ("assistant", "Auto reply for your chats"), ("doctor", "Check everything"))


async def set_commands(bot):
    """The command menu next to the message box: admins see their extra commands."""
    try:
        await bot.set_my_commands([BotCommand(c, d) for c, d in USER_COMMANDS])
        for admin in core.ADMIN_IDS:
            try:
                await bot.set_my_commands([BotCommand(c, d) for c, d in ADMIN_COMMANDS + USER_COMMANDS],
                                          scope=BotCommandScopeChat(admin))
            except BadRequest:
                pass  # this admin has not opened the bot yet
    except TelegramError as e:
        log.warning("set commands: %s", e)


async def post_init(app):
    app.bot_data["heartbeat"] = asyncio.get_running_loop().create_task(guardian.heartbeat())
    guardian.start_watchdog(lambda: (hosting.shutdown_all(), premium.shutdown()))
    if core.RECOVERED:
        for admin in core.ADMIN_IDS:
            await ui.push(app.bot, admin, "♻️ The database was damaged or missing and was restored from a backup.")
    premium.migrate()
    core.rotating_backup()  # there is a good copy from the first minute
    web.on_address = lambda: premium.address_changed(app.bot)
    await web.start_server()  # public links for premium projects; also the health check port
    log.info("premium emoji loaded: %d", ui.load_emoji_map())
    await set_commands(app.bot)
    app.create_task(hosting.reconcile_on_startup(app.bot))  # in background so the bot answers at once
    app.create_task(premium.relaunch(app))


async def post_shutdown(app):
    hosting.shutdown_all()
    premium.shutdown()
    web.stop_server()
    core.flush()


async def group_filter(update, context):
    try:
        await features.handle_group_message(update, context)
    except TelegramError as e:
        log.warning("group filter: %s", e)


def build_app():
    request = HTTPXRequest(connect_timeout=15, read_timeout=30, write_timeout=60, pool_timeout=15,
                           connection_pool_size=64)
    updates = HTTPXRequest(connect_timeout=15, read_timeout=40, pool_timeout=15, connection_pool_size=4)
    app = (Application.builder().token(core.BOT_TOKEN).request(request).get_updates_request(updates)
           .concurrent_updates(True).post_init(post_init).post_shutdown(post_shutdown).build())
    app.add_error_handler(error_handler)
    app.add_handler(TypeHandler(Update, business), group=-5)
    private = filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE

    app.add_handler(CommandHandler("start", handlers.start, filters=filters.UpdateType.MESSAGE))
    for cmd in ["gen", "bulk", "help", "about", "id", "ping", "admin", "emojiid"]:
        app.add_handler(CommandHandler(cmd, handlers.simple_cmd, filters=filters.UpdateType.MESSAGE))
    app.add_handler(CommandHandler("cancel", handlers.cancel_cmd, filters=private))
    app.add_handler(CommandHandler("closeticket", handlers.closeticket_cmd, filters=private))
    app.add_handler(CommandHandler("paysupport", handlers.paysupport_cmd, filters=private))
    app.add_handler(CommandHandler("refund", handlers.refund_cmd, filters=private))
    app.add_handler(CommandHandler("assistant", handlers.assistant_cmd, filters=private))
    app.add_handler(CommandHandler("doctor", handlers.doctor_cmd, filters=private))
    app.add_handler(CommandHandler("groupsettings", features.group_settings_cmd, filters=filters.UpdateType.MESSAGE))
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, features.welcome_members), group=1)
    app.add_handler(CallbackQueryHandler(handlers.callback))
    app.add_handler(ChatJoinRequestHandler(handlers.on_join_request))
    app.add_handler(PreCheckoutQueryHandler(handlers.precheckout))
    app.add_handler(ChatMemberHandler(features.on_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))

    app.add_handler(MessageHandler(filters.ChatType.GROUPS, group_filter), group=-2)
    app.add_handler(MessageHandler(private & ~filters.COMMAND & ~filters.SUCCESSFUL_PAYMENT,
                                   handlers.admin_content_capture), group=-1)
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, handlers.successful_payment))
    app.add_handler(MessageHandler(private & filters.TEXT & ~filters.COMMAND, handlers.text_handler))
    app.add_handler(MessageHandler(private & filters.COMMAND, handlers.unknown_cmd))

    jobs = app.job_queue
    if jobs:
        for job, every in ((autosave_job, core.AUTOSAVE_MINUTES * 60), (hosting.billing_job, core.BILLING_TICK_SECONDS),
                           (hosting.health_job, core.HOST_HEALTHCHECK_SECONDS)):
            jobs.run_repeating(job, interval=every, first=every)
        jobs.run_repeating(premium.tick_job, interval=10, first=10)
        jobs.run_repeating(guardian.backup_job, interval=3600, first=120)
    else:
        log.warning('JobQueue missing: pip install "python-telegram-bot[job-queue]"')
    return app


def main():
    core.validate_config()
    guardian.single_instance()
    harden()
    if core.DATA_DIR.startswith(("/storage/", "/sdcard")):
        log.warning("The bot is in shared storage: other apps can read .env and the database. Move it to the Termux home folder.")
    app = build_app()
    log.info("%s | %s", core.BRAND, core.VERSION)
    if not core.DOCKER_AVAILABLE:
        log.warning("Docker not available: hosted code is NOT sandboxed. Approve only code you have reviewed.")
    # pending updates are kept so payments made while offline are still credited
    # bootstrap_retries=-1: if Telegram is unreachable at startup, keep trying instead of exiting
    app.run_polling(allowed_updates=Update.ALL_TYPES, timeout=30, drop_pending_updates=False,
                    bootstrap_retries=-1)


if __name__ == "__main__":
    main()
