"""Admin-only printable PDF for a user-selected date interval, delivered in Telegram."""

from __future__ import annotations

import asyncio
import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, Message

import analytics
import printable_report
from telegram_ui import access

log = logging.getLogger(__name__)
router = Router(name="print_report")


class ReportPeriod(StatesGroup):
    waiting = State()


async def start_report(message: Message, state: FSMContext, user=None) -> None:
    # Privacy: do not send a full customer review report into public/team chats.
    if message.chat.type != "private":
        await message.answer("📄 Для печатного отчёта откройте бота в личных сообщениях и отправьте /print_report.")
        return
    if not access.restricted():
        await message.answer(
            "⚠️ Печатный отчёт содержит данные гостей. Сначала администратор проекта "
            "должен заполнить ADMIN_IDS в Railway; затем повторите /print_report."
        )
        return
    if not access.is_admin(user or message.from_user):
        await message.answer(access.DENIED)
        return
    await state.set_state(ReportPeriod.waiting)
    await message.answer(
        "📄 <b>Печатный отчёт с текстами отзывов</b>\n\n"
        "Укажите начало и конец периода, например:\n"
        "<code>01.11.2026 30.11.2026</code>\n\n"
        "Отчёт придёт PDF-файлом: его можно скачать, переслать по почте или распечатать.\n"
        "Отмена — /cancel"
    )


@router.message(Command("print_report"))
async def cmd_print_report(message: Message, state: FSMContext) -> None:
    await start_report(message, state)


@router.message(Command("cancel"), ReportPeriod.waiting)
async def cancel_report(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Формирование отчёта отменено.")


@router.message(ReportPeriod.waiting, F.text & ~F.text.startswith("/"))
async def receive_report_period(message: Message, state: FSMContext, conn) -> None:
    if not access.restricted() or not access.is_admin(message.from_user) or message.chat.type != "private":
        await state.clear()
        await message.answer(access.DENIED)
        return
    try:
        period = analytics.parse_period(message.text)
    except ValueError as exc:
        await message.answer(f"{exc}. Укажите две даты или отправьте /cancel.")
        return

    await state.clear()
    waiting = await message.answer("⏳ Готовлю печатный PDF-отчёт…")
    try:
        content, count = await asyncio.to_thread(printable_report.generate, conn, period)
        await message.answer_document(
            BufferedInputFile(content, filename=printable_report.report_filename(period)),
            caption=(f"📄 Отчёт «Капучино» за {period.label()} · {count} отзывов. "
                     "PDF можно отправить по email и распечатать."),
        )
    except ValueError as exc:
        await message.answer(str(exc))
    except Exception:
        log.exception("не удалось сформировать печатный отчёт")
        await message.answer("Не удалось сформировать PDF. Сообщите администратору бота.")
    finally:
        try:
            await waiting.delete()
        except Exception:
            pass
