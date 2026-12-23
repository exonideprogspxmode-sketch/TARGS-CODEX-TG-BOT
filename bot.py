import logging
from telegram import Update
from telegram.ext import (Application,CommandHandler,MessageHandler,CallbackQueryHandler,
                           ChatJoinRequestHandler,PreCheckoutQueryHandler,filters)
from telegram.request import HTTPXRequest
from telegram.error import TimedOut,NetworkError
from config import BOT_TOKEN,BRAND,DEVELOPER,validate_config,AUTOSAVE_MINUTES,BILLING_TICK_SECONDS,HOST_HEALTHCHECK_SECONDS
import handlers
import database
import hosting

logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log=logging.getLogger("targs_code_bot")

async def error_handler(update,context):
    if isinstance(context.error,(TimedOut,NetworkError)): return
    log.exception("Unhandled error while processing update",exc_info=context.error)
    
async def _autosave_job(context):
    path=database.rotating_backup()
    if path: log.info(f"autosave snapshot -> {path}")
    
async def _billing_job(context):
    stopped=hosting.enforce_billing(BILLING_TICK_SECONDS)
    for rec in stopped:
        try:
            await context.bot.send_message(rec["owner"],f"Bot #{rec['id']} was stopped - your hosting time ran out. Buy a plan to keep it running.")
        except Exception: pass
        
async def _healthcheck_job(context):
    crashed=hosting.health_check()
    for rec in crashed:
        try:
            await context.bot.send_message(rec["owner"],
                f"⚠ Bot #{rec['id']} crashed and was marked 'crashed'. Open Hosting Server > My Hosted Bots > "
                f"this bot > Terminal to see why, fix your code/requirements.txt, then tap Start again.")
        except Exception: pass
        
async def _post_init(app):
    res=hosting.reconcile_on_startup()
    if res["relaunched"]: log.info(f"reconcile: relaunched {len(res['relaunched'])} hosted bot(s) after restart")
    for rec in res["missing_source"]:
        try: await app.bot.send_message(rec["owner"],f"Bot #{rec['id']}: the hosting server was restarted and your bot's files were lost (ephemeral disk). Please re-upload it.")
        except Exception: pass
    for rec in res["failed"]:
        try: await app.bot.send_message(rec["owner"],f"Bot #{rec['id']}: the hosting server restarted and your bot failed to relaunch automatically. Open My Hosted Bots to check the Terminal and tap Start again.")
        except Exception: pass
        
def main():
    validate_config()
    request=HTTPXRequest(connect_timeout=30,read_timeout=30,write_timeout=30,pool_timeout=30,connection_pool_size=64)
    updates_request=HTTPXRequest(connect_timeout=30,read_timeout=40,write_timeout=30,pool_timeout=30,connection_pool_size=16)
    app=(Application.builder().token(BOT_TOKEN).request(request).get_updates_request(updates_request)
         .concurrent_updates(True).post_init(_post_init).build())
    app.add_error_handler(error_handler)
    app.add_handler(CommandHandler("start",handlers.start))
    for cmd in ["gen","bulk","help","about","id","ping","admin","emojiid"]:
        app.add_handler(CommandHandler(cmd,handlers.simple_cmd))
        
    app.add_handler(CommandHandler("closeticket",handlers.closeticket_cmd))
    app.add_handler(CallbackQueryHandler(handlers.callback))
    app.add_handler(ChatJoinRequestHandler(handlers.on_join_request))
    app.add_handler(PreCheckoutQueryHandler(handlers.precheckout))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT,handlers.successful_payment))
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND,handlers.admin_content_capture),group=-1)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,handlers.text_handler))
    
    app.add_handler(MessageHandler(filters.COMMAND,handlers.unknown_cmd))
    if app.job_queue:
        app.job_queue.run_repeating(_autosave_job,interval=AUTOSAVE_MINUTES*60,first=AUTOSAVE_MINUTES*60)
        app.job_queue.run_repeating(_billing_job,interval=BILLING_TICK_SECONDS,first=BILLING_TICK_SECONDS)
        app.job_queue.run_repeating(_healthcheck_job,interval=HOST_HEALTHCHECK_SECONDS,first=HOST_HEALTHCHECK_SECONDS)
    else:
        log.warning("JobQueue unavailable (install python-telegram-bot[job-queue]) - autosave, billing and hosting health-check ticks are OFF")
    log.info(f"{BRAND} Bot Online | Developer: {DEVELOPER}")
    app.run_polling(allowed_updates=Update.ALL_TYPES,timeout=30,drop_pending_updates=True)
if __name__=="__main__": main()
