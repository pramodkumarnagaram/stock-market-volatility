from __future__ import annotations

from abc import ABC, abstractmethod
from email.message import EmailMessage
import smtplib

from lowday_lab.models import Signal


class AlertSink(ABC):
    @abstractmethod
    def send(self, signal: Signal) -> None:
        raise NotImplementedError


class ConsoleAlertSink(AlertSink):
    def send(self, signal: Signal) -> None:
        print(signal.message)


class SmtpEmailAlertSink(AlertSink):
    def __init__(self, host: str, port: int, username: str, password: str, sender: str, recipient: str):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.sender = sender
        self.recipient = recipient

    def send(self, signal: Signal) -> None:
        message = EmailMessage()
        message["Subject"] = f"Paper trade alert: {signal.symbol}"
        message["From"] = self.sender
        message["To"] = self.recipient
        message.set_content(signal.message)

        with smtplib.SMTP_SSL(self.host, self.port) as smtp:
            smtp.login(self.username, self.password)
            smtp.send_message(message)
