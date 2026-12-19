"""Gmail delivery for account-verification messages."""

import re
import smtplib
import ssl
from email.message import EmailMessage


SERVICE = "Fantasy XI Gmail"


def normalize_email(value):
    """Accept ordinary email addresses and normalize the domain for comparison."""
    if not isinstance(value, str):
        raise ValueError("Enter a valid email address.")
    value = value.strip()
    local, separator, domain = value.rpartition("@")
    try:
        domain = domain.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise ValueError("Enter a valid email address.") from None
    labels = domain.split(".")
    if (not separator or not 1 <= len(local) <= 64 or not 1 <= len(value) <= 254
            or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+", local)
            or local.startswith(".") or local.endswith(".") or ".." in local
            or len(labels) < 2 or any(not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                                     for label in labels)
            or len(local) + 1 + len(domain) > 254):
        raise ValueError("Enter a valid email address.")
    return f"{local}@{domain}"


class EmailDeliveryError(ValueError):
    """A delivery failure without disclosing SMTP credentials or server replies."""


class GmailSender:
    def __init__(self, address, app_password):
        self.address = normalize_email(address)
        self.app_password = app_password

    @classmethod
    def configured(cls):
        try:
            import keyring
        except ImportError:
            return None
        try:
            address = keyring.get_password(SERVICE, "sender")
            password = keyring.get_password(SERVICE, "app_password")
        except (OSError, RuntimeError, ValueError, keyring.errors.KeyringError):
            return None
        if not address or not password:
            return None
        return cls(address, password)

    def _connect(self):
        context = ssl.create_default_context()
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        return smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=8, context=context)

    def check_credentials(self):
        try:
            with self._connect() as smtp:
                smtp.login(self.address, self.app_password)
        except (OSError, smtplib.SMTPException):
            raise EmailDeliveryError("Could not authenticate the Gmail sender. Check the app password.") from None

    def send_code(self, address, code):
        message = EmailMessage()
        message["Subject"] = "Fantasy XI - email verification"
        message["From"] = self.address
        message["To"] = normalize_email(address)
        message.set_content(f"Your Fantasy XI verification code is {code}.\n"
                            "The code expires in 10 minutes and can be used once.\n"
                            "If you did not request it, you can ignore this message.")
        try:
            with self._connect() as smtp:
                smtp.login(self.address, self.app_password)
                smtp.send_message(message)
        except (OSError, smtplib.SMTPException):
            raise EmailDeliveryError("Could not deliver the verification email. Try again shortly.") from None
