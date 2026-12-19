"""Configure the project Gmail sender in the operating system credential store."""

from getpass import getpass

import keyring

from email_service import GmailSender, SERVICE


def main():
    address = input("Gmail sender address: ").strip()
    password = getpass("Gmail app password (hidden): ").replace(" ", "")
    if len(password) != 16:
        raise ValueError("Enter a 16-character Google app password.")
    sender = GmailSender(address, password)
    sender.check_credentials()
    keyring.set_password(SERVICE, "sender", sender.address)
    keyring.set_password(SERVICE, "app_password", password)
    print("Gmail sender verified and saved in your operating-system credential store.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, keyring.errors.KeyringError) as error:
        raise SystemExit(f"Setup failed: {error}") from None
