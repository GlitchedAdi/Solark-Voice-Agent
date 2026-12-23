"""One-time setup, in a console window: the Gemini key, Gmail and Slack."""
import json
import webbrowser
from pathlib import Path
from urllib.parse import quote

from . import vault

SLACK_MANIFEST = {
    "display_information": {"name": "Sol", "description": "My personal voice assistant"},
    "oauth_config": {"scopes": {"user": [
        "channels:read", "groups:read", "im:read", "mpim:read",
        "channels:history", "groups:history", "im:history", "mpim:history",
        "users:read", "search:read", "chat:write"]}},
    "settings": {"org_deploy_enabled": False, "socket_mode_enabled": False, "token_rotation_enabled": False},
}


def ask(prompt: str) -> str:
    return input(f"{prompt}\n> ").strip().strip("\"'")


def yes(prompt: str) -> bool:
    return ask(f"{prompt} (y/n)").lower().startswith("y")


def private_data_ok(what: str) -> bool:
    print(f"""
  BEFORE YOU CONNECT {what.upper()}: Sol sends what it reads to Gemini. On a free key, Google may use that to
  improve its products, and people may review it. Google says not to send personal or confidential
  information on a free key. Google doesn't use paid requests that way. To switch, turn on billing for
  the key's project at https://aistudio.google.com/apikey
""")
    return yes(f"Connect {what} now?")


def gemini():
    from google import genai
    from google.genai import errors
    print("""
GEMINI KEY

  1. A page opens where you can create a key. Create one and copy it.
  2. Paste it here.

  PLEASE READ. On a free key, Google may use what you send to improve its products, and people
  may review it. Google says not to send personal or confidential information on a free key.
  Your mail and Slack count as that. Turn on billing for the key's project before connecting them:
  Google does not use paid requests that way.
""")
    webbrowser.open("https://aistudio.google.com/apikey")
    while key := ask("Paste the key (or press Enter to skip)"):
        try:
            client = genai.Client(api_key=key)   # kept in a variable: it closes itself when dropped
            next(iter(client.models.list(config={"page_size": 1})))
        except errors.APIError as e:
            print(f"  Google did not accept it: {e.message}\n  A new key can take a minute to start working.\n")
            continue
        vault.put("gemini", key)
        print("  Saved, encrypted for your Windows account.")
        return


def openrouter():
    from .openrouter import Router, RouterError
    print("""
OPENROUTER KEY

  Sol uses it when Gemini refuses or doesn't answer. OpenRouter then picks a suitable model for each request.

  1. A page opens where you can create a key. It starts with sk-or-v1-
     Give it a credit limit there, so that a mistake can't become expensive.
  2. Paste it here.

  The automatic choice uses paid models, so the account needs some credit. What you say, and what Sol reads
  for you, then goes to OpenRouter and the company whose model it picks. Sol only allows companies that say
  they don't keep it or train on it.
""")
    webbrowser.open("https://openrouter.ai/settings/keys")
    while key := ask("Paste the key (or press Enter to skip)"):
        if not key.startswith("sk-or-"):
            print("  That isn't an OpenRouter key. It starts with sk-or-\n")
            continue
        try:
            about = Router(key).check()
        except RouterError as e:
            print(f"  OpenRouter did not accept it: {e.message}\n")
            continue
        vault.put("openrouter", key)
        print("  Saved, encrypted for your Windows account.")
        if about.get("is_free_tier"):
            print("  This account has never bought credit, so paid models won't answer yet. Add some at\n"
                  "  https://openrouter.ai/settings/credits, or set openrouter_model to \"openrouter/free\" and\n"
                  "  openrouter_private to false in config.toml.")
        return


def _client_file() -> Path | None:
    downloads = Path.home() / "Downloads"
    found = sorted(downloads.glob("client_secret*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if found and yes(f"Found {found[0].name} in Downloads. Use it?"):
        return found[0]
    while name := ask("Drag the downloaded JSON file into this window, then press Enter (or just Enter to skip)"):
        if Path(name).is_file():
            return Path(name)
        print("  That file doesn't exist.")
    return None


def gmail():
    from google_auth_oauthlib.flow import InstalledAppFlow
    from .tools.mail import SCOPES, mail
    print("""
GMAIL

  Google needs you to create your own private sign-in for Sol. It takes about five minutes, once.
  Four pages open one after another. Use the Google account whose mail Sol should read.
""")
    if not private_data_ok("Gmail"):
        return
    steps = [
        ("https://console.cloud.google.com/projectcreate", "Create a project. Any name works."),
        ("https://console.cloud.google.com/apis/library/gmail.googleapis.com",
         "Check that the new project is selected at the top, then press Enable."),
        ("https://console.cloud.google.com/auth/overview",
         "Press Get started. Give it the name Sol and your email address.\n"
         "     For Audience choose INTERNAL if it is offered (work accounts). It never expires.\n"
         "     With a personal gmail.com account only External is offered. Choose it, then add\n"
         "     yourself under Audience > Test users. Google will then ask you to sign in again every 7 days."),
        ("https://console.cloud.google.com/auth/clients",
         "Press Create client, choose Desktop app, press Create, then Download JSON."),
    ]
    for n, (url, text) in enumerate(steps, 1):
        input(f"  Step {n}: {text}\n     Press Enter to open the page.")
        webbrowser.open(url)
    file = _client_file()
    if file is None:
        return
    try:
        flow = InstalledAppFlow.from_client_secrets_file(str(file), SCOPES)
    except (ValueError, KeyError) as e:
        print(f"  That isn't a Desktop app sign-in file: {e}")
        return
    print("\n  Your browser opens now. Sign in and allow access.")
    print("  If your company blocks it, its Google Workspace admin has to approve the app.\n")
    creds = flow.run_local_server(port=0, timeout_seconds=300, prompt="consent",
                                  authorization_prompt_message="  If it doesn't open, go to: {url}",
                                  success_message="Sol is connected. You can close this tab.")
    if not set(SCOPES) <= set(creds.granted_scopes or creds.scopes or []):
        print("  The box that lets Sol manage your mail wasn't ticked. Please run this again and tick it.")
        return
    vault.put("gmail", creds.to_json())
    print(f"  Connected to {mail.call('GET', '/profile')['emailAddress']}.")
    if file.parent == Path.home() / "Downloads" and yes(f"Delete {file.name} from Downloads? It isn't needed now"):
        file.unlink()


def slack():
    from slack_sdk import WebClient
    from slack_sdk.errors import SlackApiError
    print("""
SLACK

  You create a small private Slack app that acts as you. It takes about two minutes, once.

  1. A page opens with everything filled in. Pick your workspace, press Next, then Create.
  2. On the left choose OAuth & Permissions, press Install, then Allow.
     If it says "Request to install", a workspace admin has to approve it first.
  3. Copy the User OAuth Token. It starts with xoxp-
  4. Paste it here.

  Leave the app private. Sharing it makes Slack slow it down to one request a minute.
""")
    if not private_data_ok("Slack"):
        return
    webbrowser.open("https://api.slack.com/apps?new_app=1&manifest_json=" + quote(json.dumps(SLACK_MANIFEST)))
    while token := ask("Paste the token (or press Enter to skip)"):
        if not token.startswith("xoxp-"):
            print("  That isn't the User OAuth Token. It starts with xoxp-\n")
            continue
        try:
            who = WebClient(token).auth_test()
        except SlackApiError as e:
            print(f"  Slack did not accept it: {e.response['error']}\n")
            continue
        vault.put("slack", token)
        print(f"  Connected to {who['team']} as {who['user']}. Saved, encrypted for your Windows account.")
        return


SERVICES = {"gemini": gemini, "openrouter": openrouter, "gmail": gmail, "slack": slack}


def run(service: str):
    chosen = SERVICES if service == "all" else {service: SERVICES[service]}
    for name, setup in chosen.items():
        connected = vault.gemini_key() if name == "gemini" else vault.get(name)
        if service == "all" and not yes(f"\nSet up {name.capitalize()}{' again' if connected else ''}?"):
            continue
        try:
            setup()
        except KeyboardInterrupt:
            print("\n  Skipped.")
        except Exception as e:
            print(f"\n  That didn't work: {type(e).__name__}: {e}")
    input("\nAll done. Press Enter to close this window.")
