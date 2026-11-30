"""Run WatchMonk in one local Python process. Never print credentials."""
import asyncio
import logging
import sys


def main():
    # PTB/HTTP exceptions and request URLs can contain the bot token. Do not emit them.
    logging.disable(logging.CRITICAL)
    try:
        from config import load_settings, ConfigError
        settings=load_settings()
    except ImportError:
        print('Missing dependency. Run: python -m pip install -r requirements.txt')
        return 2
    except ConfigError as e:
        print(f'Configuration error: {e}')
        return 2
    try:
        from bot.bot_controller import Controller
        from telegram.error import InvalidToken, NetworkError, Conflict
    except ImportError:
        print('Missing dependency. Run: python -m pip install -r requirements.txt')
        return 2
    try:
        asyncio.set_event_loop(asyncio.new_event_loop())
        controller=Controller(settings)
        print('WatchMonk\n[OK] Private configuration validated\n[OK] RBAC and workspace initialized\nConnecting to Telegram…')
        controller.build().run_polling(allowed_updates=['message','callback_query'],bootstrap_retries=0,drop_pending_updates=True)
    except InvalidToken:
        print('Telegram rejected the bot token. Check your private .env file.'); return 2
    except Conflict:
        print('Another bot instance may be using this token. Stop it and retry.'); return 2
    except NetworkError:
        print('Telegram connection could not be established. Check internet access and retry.'); return 2
    except KeyboardInterrupt:
        pass
    except Exception:
        print('WatchMonk could not start or stopped unexpectedly. Check configuration, permissions and dependencies.'); return 2
    print('WatchMonk stopped.')
    return 0

if __name__=='__main__':
    sys.exit(main())
