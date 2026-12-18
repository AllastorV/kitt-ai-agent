from __future__ import annotations

import asyncio
import logging
import tempfile
import time
import uuid
from pathlib import Path
from typing import Awaitable, Callable

from kitt.config import KittConfig
from kitt.core.orchestrator import KittOrchestrator
from kitt.core.safety import ApprovalGate
from kitt.core.screen import capture_screen, inbox_dir
from kitt.voice.stt import LocalWhisperSTT
from kitt.voice.tts import KittTTS
from kitt.core.i18n import language, t

_LOG = logging.getLogger("kitt.telegram")

SendVoiceFn = Callable[[int, Path], Awaitable[None]]
SendTextFn = Callable[[int, str], Awaitable[None]]
_MAX_DOWNLOAD = 20 * 1024 * 1024
_FILE_PROMPT = "Bu dosyaya bak ve ne olduğunu kısaca söyle."


def inbox_name(original: str, fallback_suffix: str) -> str:
    suffix = Path(original).suffix.lower() if original else ""
    if not suffix or len(suffix) > 8 or not suffix[1:].isalnum():
        suffix = fallback_suffix
    return f"tg_{uuid.uuid4().hex[:10]}{suffix}"


class TelegramChannel:
    def __init__(
        self,
        cfg: KittConfig,
        orchestrator: KittOrchestrator | None,
        stt: LocalWhisperSTT | None,
        tts: KittTTS | None,
        approval_gate: ApprovalGate,
    ) -> None:
        self._cfg = cfg
        self._orchestrator = orchestrator
        self._stt = stt
        self._tts = tts
        self._approval_gate = approval_gate
        self._voice_enabled = bool(cfg.telegram_voice_enabled)
        self._app = None
        self._chat_id = int(cfg.allowed_user_id)
        self._last_activity = 0.0

    def touch_activity(self, now: float | None = None) -> None:
        self._last_activity = time.monotonic() if now is None else float(now)

    def is_session_active(self, timeout_s: float = 600.0, now: float | None = None) -> bool:
        if self._last_activity <= 0.0:
            return False
        current = time.monotonic() if now is None else float(now)
        return (current - self._last_activity) <= timeout_s

    @property
    def voice_enabled(self) -> bool:
        return self._voice_enabled

    @property
    def is_running(self) -> bool:
        return self._app is not None and self._chat_id > 0

    def update_config(self, cfg: KittConfig) -> None:
        self._cfg = cfg
        self._voice_enabled = bool(cfg.telegram_voice_enabled)
        self._chat_id = int(cfg.allowed_user_id)

    def _speaks(self) -> bool:
        return self._voice_enabled and self._tts is not None and not getattr(self._tts, "silent", False)

    def set_voice_mode(self, enabled: bool) -> bool:
        self._voice_enabled = bool(enabled)
        return self._voice_enabled

    def is_authorized(self, user_id: int | None) -> bool:
        allowed = int(self._cfg.allowed_user_id)
        if allowed <= 0 or user_id is None:
            return False
        return int(user_id) == allowed

    async def process_text_message(
        self,
        user_id: int | None,
        chat_id: int,
        text: str,
        send_voice: SendVoiceFn,
        send_text: SendTextFn,
        attachments: list[str] | None = None,
        spoken: bool = False,
    ) -> None:
        if not self.is_authorized(user_id):
            return
        self.touch_activity()
        if chat_id == int(self._cfg.allowed_user_id):
            self._chat_id = chat_id
        if self._orchestrator is None:
            return
        _LOG.info("tg_in user=%s len=%d", user_id, len(text))
        await self._send_action(chat_id, "typing")
        resp = await self._orchestrator.handle_input(text, origin="telegram", attachments=attachments, spoken=spoken)
        _LOG.info("tg_brain_done spoken_len=%d", len(resp.spoken_text or ""))
        if self._speaks() and resp.spoken_text:
            ogg: Path | None = None
            try:
                await self._send_action(chat_id, "record_voice")
                ogg = await self._tts.synthesize_ogg(resp.spoken_text)
                await send_voice(chat_id, ogg)
                _LOG.info("tg_voice_sent")
            except Exception as exc:
                _LOG.warning("tg_voice_fallback err=%s", exc)
                await send_text(chat_id, resp.spoken_text)
            finally:
                if ogg is not None and ogg.exists() and ogg.parent == Path(tempfile.gettempdir()):
                    try:
                        ogg.unlink()
                    except OSError:
                        pass
            if resp.code_or_log:
                await send_text(chat_id, f"```\n{resp.code_or_log[:3800]}\n```")
            return
        parts = [p for p in (resp.spoken_text, resp.code_or_log) if p]
        if parts:
            await send_text(chat_id, "\n\n".join(parts)[:4000])
            _LOG.info("tg_text_sent")

    def handle_approval_callback(self, user_id: int | None, data: str) -> bool:
        if not self.is_authorized(user_id):
            return False
        self.touch_activity()
        if data.startswith("approve:"):
            return self._approval_gate.resolve(data.split(":", 1)[1], True)
        if data.startswith("deny:"):
            return self._approval_gate.resolve(data.split(":", 1)[1], False)
        return False

    async def _send_voice_bot(self, chat_id: int, ogg_path: Path) -> None:
        if self._app is None:
            return
        with ogg_path.open("rb") as fh:
            await self._app.bot.send_voice(chat_id=chat_id, voice=fh)

    async def _send_photo_bot(self, chat_id: int, path: Path) -> None:
        if self._app is None:
            return
        with path.open("rb") as fh:
            await self._app.bot.send_photo(chat_id=chat_id, photo=fh)

    async def _send_text_bot(self, chat_id: int, text: str) -> None:
        if self._app is None:
            return
        await self._app.bot.send_message(chat_id=chat_id, text=text)

    async def _send_action(self, chat_id: int, action: str) -> None:
        if self._app is None:
            return
        try:
            await self._app.bot.send_chat_action(chat_id=chat_id, action=action)
        except Exception:
            pass

    async def send_proactive(self, text: str, voice: bool = True) -> None:
        if self._app is None or self._chat_id <= 0:
            return
        if voice and self._speaks():
            ogg: Path | None = None
            try:
                ogg = await self._tts.synthesize_ogg(text)
                await self._send_voice_bot(self._chat_id, ogg)
                return
            except Exception:
                pass
            finally:
                if ogg is not None and ogg.exists() and ogg.parent == Path(tempfile.gettempdir()):
                    try:
                        ogg.unlink()
                    except OSError:
                        pass
        await self._send_text_bot(self._chat_id, text[:4000])

    async def send_approval_request(self, req_id: str, summary: str) -> None:
        if self._app is None or self._chat_id <= 0:
            return
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup

        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Onayla", callback_data=f"approve:{req_id}"),
                    InlineKeyboardButton("Reddet", callback_data=f"deny:{req_id}"),
                ]
            ]
        )
        await self._app.bot.send_message(
            chat_id=self._chat_id,
            text=f"Onay gerekiyor ({req_id}):\n{summary}",
            reply_markup=kb,
        )

    async def start(self) -> None:
        if not self._cfg.telegram_token or int(self._cfg.allowed_user_id) <= 0:
            return
        from telegram import Update
        from telegram.ext import (
            Application,
            CallbackQueryHandler,
            CommandHandler,
            ContextTypes,
            MessageHandler,
            filters,
        )

        app = Application.builder().token(self._cfg.telegram_token).concurrent_updates(True).build()

        async def _cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            uid = update.effective_user.id if update.effective_user else None
            if not self.is_authorized(uid) or not update.effective_chat:
                return
            self.touch_activity()
            await self._send_text_bot(update.effective_chat.id, t("K.I.T.T. çevrimiçi. Dinliyorum."))

        async def _cmd_sessiz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            uid = update.effective_user.id if update.effective_user else None
            if not self.is_authorized(uid) or not update.effective_chat:
                return
            self.touch_activity()
            self.set_voice_mode(False)
            await self._send_text_bot(update.effective_chat.id, t("Sesli yanıt kapalı, metinle devam ediyorum."))

        async def _cmd_sesli(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            uid = update.effective_user.id if update.effective_user else None
            if not self.is_authorized(uid) or not update.effective_chat:
                return
            self.touch_activity()
            self.set_voice_mode(True)
            await self._send_text_bot(update.effective_chat.id, t("K.I.T.T. sesli yanıt açık."))

        async def _cmd_durum(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            uid = update.effective_user.id if update.effective_user else None
            if not self.is_authorized(uid) or not update.effective_chat:
                return
            await self.process_text_message(
                uid, update.effective_chat.id, t("aktif görevlerin durumunu özetle"), self._send_voice_bot, self._send_text_bot
            )

        async def _cmd_ajanlar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            uid = update.effective_user.id if update.effective_user else None
            if not self.is_authorized(uid) or not update.effective_chat:
                return
            self.touch_activity()
            lines = [f"{k}: {t('açık') if v else t('kapalı')}" for k, v in self._cfg.enabled_agents.items()]
            await self._send_text_bot(
                update.effective_chat.id,
                t("Yönetici beyin: {brain}\n", brain=self._cfg.manager_brain) + "\n".join(lines),
            )

        async def _cmd_iptal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            uid = update.effective_user.id if update.effective_user else None
            if not self.is_authorized(uid) or not update.effective_chat:
                return
            target = context.args[0] if context.args else ""
            await self.process_text_message(
                uid, update.effective_chat.id, t("{target} görevini iptal et", target=target), self._send_voice_bot, self._send_text_bot
            )

        async def _on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            uid = update.effective_user.id if update.effective_user else None
            if not self.is_authorized(uid) or not update.effective_chat or not update.message:
                return
            await self.process_text_message(
                uid,
                update.effective_chat.id,
                update.message.text or "",
                self._send_voice_bot,
                self._send_text_bot,
            )

        async def _on_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            uid = update.effective_user.id if update.effective_user else None
            if not self.is_authorized(uid) or not update.effective_chat or not update.message or not update.message.voice:
                return
            if self._stt is None:
                await self._send_text_bot(update.effective_chat.id, t("Yerel STT hazır değil."))
                return
            if self._orchestrator is not None:
                self._orchestrator.wake("telegram")
            tg_file = await context.bot.get_file(update.message.voice.file_id)
            tmp_ogg = Path(tempfile.gettempdir()) / f"kitt_tg_{uuid.uuid4().hex[:8]}.ogg"
            await tg_file.download_to_drive(str(tmp_ogg))
            try:
                transcript = await asyncio.to_thread(self._stt.transcribe_file, tmp_ogg, language())
            finally:
                if tmp_ogg.exists():
                    try:
                        tmp_ogg.unlink()
                    except OSError:
                        pass
            if not transcript:
                return
            await self.process_text_message(
                uid, update.effective_chat.id, transcript, self._send_voice_bot, self._send_text_bot, spoken=True
            )

        async def _on_file(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            uid = update.effective_user.id if update.effective_user else None
            msg = update.message
            if not self.is_authorized(uid) or not update.effective_chat or not msg:
                return
            if msg.photo:
                item, name = msg.photo[-1], inbox_name("", ".jpg")
            elif msg.document:
                item, name = msg.document, inbox_name(msg.document.file_name or "", ".bin")
            else:
                return
            if (item.file_size or 0) > _MAX_DOWNLOAD:
                await self._send_text_bot(update.effective_chat.id, t("Dosya 20 MB'tan büyük, Telegram üzerinden alamıyorum."))
                return
            if self._orchestrator is not None:
                self._orchestrator.wake("telegram")
            target = inbox_dir() / name
            tg_file = await context.bot.get_file(item.file_id)
            await tg_file.download_to_drive(str(target))
            _LOG.info("tg_file_in name=%s", name)
            await self.process_text_message(
                uid,
                update.effective_chat.id,
                (msg.caption or "").strip() or t(_FILE_PROMPT),
                self._send_voice_bot,
                self._send_text_bot,
                attachments=[str(target)],
            )

        async def _cmd_ekran(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            uid = update.effective_user.id if update.effective_user else None
            if not self.is_authorized(uid) or not update.effective_chat:
                return
            self.touch_activity()
            try:
                shot = await asyncio.to_thread(capture_screen)
                await self._send_photo_bot(update.effective_chat.id, shot)
            except Exception as exc:
                _LOG.warning("tg_screen_failed err=%s", exc)
                await self._send_text_bot(update.effective_chat.id, t("Ekran görüntüsü alınamadı."))

        async def _on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            query = update.callback_query
            if not query:
                return
            uid = update.effective_user.id if update.effective_user else None
            if not self.is_authorized(uid):
                return
            resolved = self.handle_approval_callback(uid, query.data or "")
            await query.answer(t("Kaydedildi.") if resolved else t("Süresi dolmuş."))

        app.add_handler(CommandHandler("start", _cmd_start))
        app.add_handler(CommandHandler(["sessiz", "mute"], _cmd_sessiz))
        app.add_handler(CommandHandler(["sesli", "voice"], _cmd_sesli))
        app.add_handler(CommandHandler(["durum", "status"], _cmd_durum))
        app.add_handler(CommandHandler(["ajanlar", "agents"], _cmd_ajanlar))
        app.add_handler(CommandHandler(["iptal", "cancel"], _cmd_iptal))
        app.add_handler(CommandHandler(["ekran", "screen"], _cmd_ekran))
        app.add_handler(MessageHandler(filters.PHOTO | filters.Document.ALL, _on_file))
        app.add_handler(CallbackQueryHandler(_on_callback))
        app.add_handler(MessageHandler(filters.VOICE, _on_voice))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, _on_text))

        started = False
        try:
            await app.initialize()
            await app.start()
            started = True
            if app.updater is not None:
                await app.updater.start_polling(drop_pending_updates=True)
        except BaseException:
            try:
                if started:
                    await app.stop()
                await app.shutdown()
            except Exception:
                pass
            raise
        self._app = app
        _LOG.info("tg_polling_started allowed_user=%s", self._cfg.allowed_user_id)

    async def stop(self) -> None:
        if self._app is None:
            return
        if self._app.updater is not None:
            await self._app.updater.stop()
        await self._app.stop()
        await self._app.shutdown()
        self._app = None
