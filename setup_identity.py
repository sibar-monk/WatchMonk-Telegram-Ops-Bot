"""Optional local-only ID discovery; stop the main bot before using this utility."""
import asyncio
import logging
import os
import re
import secrets
import time
from pathlib import Path

async def discover(token):
    from telegram import Bot
    code = 'identify-' + secrets.token_hex(5)
    print('Private setup only. Do not record or share this terminal.')
    print('Send this exact text from the intended Telegram account to YOUR bot:')
    print(code)
    print('Waiting up to 90 seconds. No message containing your ID will be sent to Telegram.')
    async with Bot(token) as bot:
        deadline = time.monotonic()+90
        offset = None
        while time.monotonic()<deadline:
            updates = await bot.get_updates(offset=offset,timeout=5,read_timeout=10,allowed_updates=['message'])
            for update in updates:
                offset=update.update_id+1
                msg=update.effective_message
                if msg and msg.chat.type=='private' and msg.text==code and update.effective_user and not update.effective_user.is_bot:
                    print('Numeric Telegram User ID (keep private):',update.effective_user.id)
                    print('Put this ID in the appropriate whitelist in .env. Close this terminal before recording.')
                    return 0
    print('No matching private message received. Run again if needed.')
    return 2

def main():
    logging.disable(logging.CRITICAL)
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parent/'.env')
        token=os.getenv('TELEGRAM_BOT_TOKEN','').strip()
        if not re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]{20,}',token):
            print('Set TELEGRAM_BOT_TOKEN in .env first.'); return 2
        return asyncio.run(discover(token))
    except KeyboardInterrupt: return 0
    except Exception:
        print('Identity setup could not connect. Check dependencies, token and internet; stop other bot instances.'); return 2

if __name__=='__main__': raise SystemExit(main())
