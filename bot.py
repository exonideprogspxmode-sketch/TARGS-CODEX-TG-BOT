"""TARGS CODE v10 - entry point.  Run:  python bot.py"""
import os
import ctypes
import asyncio
import logging
from telegram import Update, BotCommand
from telegram.ext import (Application, CommandHandler, MessageHandler, CallbackQueryHandler,
                          ChatJoinRequestHandler, PreCheckoutQueryHandler, ChatMemberHandler, filters)
from telegram.request import HTTPXRequest
from telegram.error import BadRequest, Conflict, NetworkError, TelegramError
import core
import ui
import hosting
import features
import handlers
import premium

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
    message = getattr(update, "effective_message", None)
    chat = getattr(update, "effective_chat", None)
    if message and chat and chat.type == "private":
        await ui.push(context.bot, chat.id, "⚠️ Something went wrong. Please try again, or send /cancel")


async def autosave_job(context):
    path = core.rotating_backup()
    if path:
        log.info("backup: %s", path)


async def _health(reader, writer):
    try:
        await asyncio.wait_for(reader.read(1024), 5)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK")
        await writer.drain()
    except (asyncio.TimeoutError, ConnectionError):
        pass
    finally:
        writer.close()


def harden():
    """Stop other processes of the same user from reading this bot's memory (Linux and Android)."""
    try:
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE = 0
    except (OSError, AttributeError):
        pass


async def post_init(app):
    premium.migrate()
    port = os.getenv("PORT", "")
    if port.isdigit():  # some hosting services require an open web port
        app.bot_data["health_server"] = await asyncio.start_server(_health, "0.0.0.0", int(port))
    log.info("premium emoji loaded: %d", ui.load_emoji_map())
    try:
        await app.bot.set_my_commands([BotCommand(c, d) for c, d in (
            ("start", "Main menu"), ("cancel", "Cancel current step"), ("help", "Help"), ("id", "My ID"),
            ("ping", "Status"), ("paysupport", "Payment help"))])
    except TelegramError as e:
        log.warning("set commands: %s", e)
    app.create_task(hosting.reconcile_on_startup(app.bot))  # in background so the bot answers at once
    app.create_task(premium.relaunch(app))


async def post_shutdown(app):
    hosting.shutdown_all()
    premium.shutdown()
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
    private = filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE

    app.add_handler(CommandHandler("start", handlers.start, filters=filters.UpdateType.MESSAGE))
    for cmd in ["gen", "bulk", "help", "about", "id", "ping", "admin", "emojiid"]:
        app.add_handler(CommandHandler(cmd, handlers.simple_cmd, filters=filters.UpdateType.MESSAGE))
    app.add_handler(CommandHandler("cancel", handlers.cancel_cmd, filters=private))
    app.add_handler(CommandHandler("closeticket", handlers.closeticket_cmd, filters=private))
    app.add_handler(CommandHandler("paysupport", handlers.paysupport_cmd, filters=private))
    app.add_handler(CommandHandler("refund", handlers.refund_cmd, filters=private))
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
    else:
        log.warning('JobQueue missing: pip install "python-telegram-bot[job-queue]"')
    return app


def main():
    core.validate_config()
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
