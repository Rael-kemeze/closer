"""
services/whatsapp.py - Couche d'envoi WhatsApp.

Phase 1 : SimulatorProvider (rien n'est envoyé, tout se voit dans le simulateur).
Phase 2 : MetaCloudProvider (API officielle WhatsApp Business) ou BridgeProvider
          (petit serveur Node avec Baileys / whatsapp-web.js).
Choisir avec WHATSAPP_PROVIDER = simulator | meta | bridge dans .env.
"""
import os

import requests


class WhatsAppProvider:
    name = "base"

    def reachable(self):
        return True

    def send_text(self, to, text):
        raise NotImplementedError

    def get_qr(self):
        """Renvoie une image QR (data URL) si le fournisseur en a une, sinon None."""
        return None

    def is_connected(self):
        """True si la ligne WhatsApp est déjà branchée (QR scanné)."""
        return False

    def disconnect(self):
        return False


class SimulatorProvider(WhatsAppProvider):
    name = "simulator"

    def send_text(self, to, text):
        return True  # aucun envoi réel


class MetaCloudProvider(WhatsAppProvider):
    """API officielle Meta : https://developers.facebook.com/docs/whatsapp/cloud-api"""
    name = "meta"

    def send_text(self, to, text):
        token = os.getenv("META_WHATSAPP_TOKEN")
        phone_id = os.getenv("META_PHONE_NUMBER_ID")
        try:
            r = requests.post(
                f"https://graph.facebook.com/v20.0/{phone_id}/messages",
                headers={"Authorization": f"Bearer {token}"},
                json={"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text}},
                timeout=20,
            )
            return r.ok
        except requests.RequestException:
            return False


class BridgeProvider(WhatsAppProvider):
    """
    Pont Node.js (Baileys) : une session WhatsApp par compte (session = identifiant du compte).
    Toutes les demandes portent le jeton BRIDGE_TOKEN : sans lui le pont refuse.
    """
    name = "bridge"

    def __init__(self, user_id=None):
        self.url = os.getenv("WHATSAPP_BRIDGE_URL", "http://localhost:3001").rstrip("/")
        self.session = str(user_id or "")
        self.headers = {"X-Bridge-Token": os.getenv("BRIDGE_TOKEN", "")}

    def send_text(self, to, text):
        try:
            return requests.post(f"{self.url}/send", headers=self.headers, timeout=20,
                                 json={"session": self.session, "to": to, "text": text}).ok
        except requests.RequestException:
            return False

    def _qr_state(self):
        try:
            r = requests.get(f"{self.url}/qr", headers=self.headers, params={"session": self.session}, timeout=10)
            return r.json() if r.ok else None
        except (requests.RequestException, ValueError):
            return None

    def get_qr(self):
        return (self._qr_state() or {}).get("qr")

    def is_connected(self):
        return bool((self._qr_state() or {}).get("ready"))

    def reachable(self):
        return self._qr_state() is not None

    def disconnect(self):
        try:
            return requests.post(f"{self.url}/disconnect", headers=self.headers, timeout=15,
                                 json={"session": self.session}).ok
        except requests.RequestException:
            return False


def get_provider(user_id=None):
    kind = os.getenv("WHATSAPP_PROVIDER", "simulator")
    if kind == "meta":
        return MetaCloudProvider()
    if kind == "bridge":
        return BridgeProvider(user_id)
    return SimulatorProvider()
