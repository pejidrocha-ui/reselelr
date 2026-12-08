"""creeperfud reseller — admin panel + Telegram bot."""

from colorama import Fore, Style, init as colorama_init
from flask import Flask, redirect, url_for

from admin_routes import admin_bp
from bot import start_bot
from config import Config
from models import db, seed_defaults
from payload_bridge import send_published
from telegram_api import get_me

BANNER = r"""
   ____ ____  _____ _____ ____  _____ ____  _____ _   _ ____
  / ___|  _ \| ____| ____|  _ \|  ___| __ )|  ___| | | |  _ \
 | |   | |_) |  _| |  _| | |_) | |_  |  _ \| |_  | | | | | | |
 | |___|  _ <| |___| |___|  __/|  _| | |_) |  _| | |_| | |_| |
  \____|_| \_\_____|_____|_|   |_|   |____/|_|    \___/|____/
"""


def print_banner():
    colorama_init(autoreset=True)
    print(Fore.MAGENTA + Style.BRIGHT + BANNER)
    print(Fore.MAGENTA + "  creeperfud reseller" + Style.RESET_ALL)
    print(Fore.LIGHTMAGENTA_EX + "  admin + telegram bot + build api" + Style.RESET_ALL)
    print()


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)
    db.init_app(app)
    app.register_blueprint(admin_bp)

    @app.route("/")
    def index():
        return redirect(url_for("admin.dashboard"))

    @app.route("/bridge/<token>")
    def bridge(token: str):
        return send_published(token)

    with app.app_context():
        db.create_all()
        seed_defaults()

    return app


def main():
    print_banner()
    app = create_app()
    host = Config.FLASK_HOST
    port = Config.FLASK_PORT

    bot_info = get_me()
    if bot_info:
        print(Fore.MAGENTA + f"  bot   @{bot_info.get('username')}" + Style.RESET_ALL)
    else:
        print(Fore.YELLOW + "  bot   token not verified" + Style.RESET_ALL)
    print(Fore.MAGENTA + f"  api   {Config.CREEPER_API_BASE}" + Style.RESET_ALL)
    print(Fore.MAGENTA + f"  admin http://{host}:{port}" + Style.RESET_ALL)
    print()

    start_bot(app)
    app.run(host=host, port=port, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
