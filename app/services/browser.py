import asyncio
import json
import logging
import os
import re
import uuid
from datetime import datetime

from playwright.async_api import Browser, BrowserContext, Page, async_playwright

from app.models import AuthConfig, RecordingCapture

logger = logging.getLogger(__name__)


def _slugify(text: str) -> str:
    slug = re.sub(r"https?://", "", text)
    slug = re.sub(r"[^\w\-.]", "_", slug)
    return slug[:80]


# JS injected into the page to detect user actions
LISTENER_JS = """
() => {
    if (window.__docIaListenersActive) return;
    window.__docIaListenersActive = true;

    // Internal debounce to avoid duplicate events from same action
    let lastEventTime = 0;
    function notify(data) {
        const now = Date.now();
        if (now - lastEventTime < 400) return;
        lastEventTime = now;
        window.__docIaNotify(JSON.stringify(data));
    }

    // Track clicks on interactive elements (not every click)
    document.addEventListener('click', (e) => {
        const target = e.target.closest(
            'button, a, select, input[type="submit"], input[type="button"], ' +
            '[role="button"], [role="tab"], [role="combobox"], [role="menuitem"], ' +
            '.p-dropdown, .p-button, .p-multiselect, .p-calendar, .p-checkbox, .p-radiobutton, ' +
            '.mat-option, .mat-select, .mat-checkbox, .mat-radio-button, ' +
            '[data-bs-toggle], [data-toggle], details > summary, .accordion-button, ' +
            '.p-dropdown-item, .p-listbox-item, .dropdown-item, .menu-item, ' +
            'li[role="option"], .p-autocomplete-item'
        );
        if (!target) return;

        const text = (target.textContent || '').trim().substring(0, 80);
        const ariaLabel = target.getAttribute('aria-label') || '';
        const title = target.getAttribute('title') || '';
        const desc = text || ariaLabel || title || target.tagName;
        notify({ type: 'click', description: 'Click en: ' + desc });
    }, true);

    // Track form changes (selects, checkboxes, radios)
    document.addEventListener('change', (e) => {
        const el = e.target;
        const tag = el.tagName.toLowerCase();
        const name = el.name || el.id || tag;

        if (tag === 'select') {
            const selected = el.options[el.selectedIndex];
            const text = selected ? selected.textContent.trim() : '';
            notify({ type: 'select_change', description: 'Seleccionado: ' + text + ' en ' + name });
        } else if (el.type === 'checkbox' || el.type === 'radio') {
            const label = el.closest('label')?.textContent?.trim() ||
                          document.querySelector('label[for="' + el.id + '"]')?.textContent?.trim() || name;
            notify({ type: 'input_change', description: (el.checked ? 'Activado' : 'Desactivado') + ': ' + label.substring(0, 60) });
        }
    }, true);

    // Track form submissions
    document.addEventListener('submit', (e) => {
        const form = e.target;
        const name = form.name || form.id || 'formulario';
        notify({ type: 'form_submit', description: 'Formulario enviado: ' + name });
    }, true);

    // MutationObserver for modals, toasts, success messages, dropdowns
    new MutationObserver((mutations) => {
        for (const m of mutations) {
            for (const node of m.addedNodes) {
                if (node.nodeType !== 1) continue;
                const el = node;
                if (!el.matches) continue;

                // Detect modals/dialogs
                const isModal = (
                    el.matches('.modal, [role="dialog"], [role="alertdialog"], .p-dialog, .p-confirm-dialog, .cdk-overlay-pane, .MuiDialog-root, .p-overlay-panel, .swal2-container') ||
                    (el.querySelector && el.querySelector('[role="dialog"], [role="alertdialog"], .modal, .p-dialog, .swal2-popup'))
                );
                if (isModal) {
                    // Try to get modal title
                    const titleEl = el.querySelector('.modal-title, .p-dialog-title, .swal2-title, h2, h3');
                    const title = titleEl ? titleEl.textContent.trim().substring(0, 60) : '';
                    notify({ type: 'modal', description: 'Modal abierto' + (title ? ': ' + title : '') });
                    return;
                }

                // Detect success/error/info messages (toasts, alerts)
                const isMessage = el.matches(
                    '.p-toast, .p-messages, .p-message, .toast, .alert, .notification, ' +
                    '[role="alert"], [role="status"], .Toastify, .swal2-popup, ' +
                    '.snackbar, .MuiSnackbar-root, .MuiAlert-root, .p-toast-message'
                );
                if (isMessage) {
                    const msgText = el.textContent.trim().substring(0, 100);
                    notify({ type: 'message', description: 'Mensaje: ' + msgText });
                    return;
                }

                // Detect dropdown panels
                const isDropdown = el.matches(
                    '.p-dropdown-panel, .p-multiselect-panel, .p-autocomplete-panel, ' +
                    '.mat-select-panel, .mat-autocomplete-panel, .mat-menu-panel, ' +
                    '.dropdown-menu, [role="listbox"], [role="menu"]'
                );
                if (isDropdown) {
                    notify({ type: 'dropdown', description: 'Panel desplegable abierto' });
                    return;
                }
            }
        }
    }).observe(document.body, {childList: true, subtree: true});
}
"""


class RecordingSession:
    """Manages a live browser recording session where the user navigates manually."""

    def __init__(self):
        self._playwright = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._captures: list[RecordingCapture] = []
        self._output_dir: str = ""
        self._capture_count: int = 0
        self._active: bool = False
        self._capture_lock = asyncio.Lock()
        self._last_capture_time: float = 0
        self._last_event_desc: str = ""
        self._pending_event: dict | None = None
        self._pending_task: asyncio.Task | None = None

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def capture_count(self) -> int:
        return len(self._captures)

    @property
    def captures(self) -> list[RecordingCapture]:
        return list(self._captures)

    async def start(self, url: str, output_dir: str):
        """Open a visible browser, authenticate if needed, navigate to URL."""
        self._output_dir = output_dir
        os.makedirs(output_dir, exist_ok=True)
        self._captures = []
        self._capture_count = 0
        self._active = True
        self._last_event_desc = ""
        self._pending_event = None
        self._pending_task = None

        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(headless=False)
        self._context = await self._browser.new_context(
            viewport={"width": 1280, "height": 900}
        )
        self._page = await self._context.new_page()

        # Navigate to target URL (user logs in manually if needed)
        await self._page.goto(url, wait_until="networkidle", timeout=30000)
        await self._page.wait_for_timeout(1500)

        # Take initial screenshot
        await self._take_capture("load", "Página cargada inicialmente")

        # Detect browser close
        self._browser.on("disconnected", self._on_browser_closed)

        # Set up event listeners
        await self._setup_listeners()

    def _on_browser_closed(self):
        """Called when the user closes the browser window."""
        logger.info("Browser closed by user")
        self._active = False

    async def _setup_listeners(self):
        """Inject JS listeners and set up Playwright event handlers."""
        # Expose callback function to the page
        await self._page.expose_function("__docIaNotify", self._on_user_action)

        # Inject the JS event listeners
        await self._page.evaluate(LISTENER_JS)

        # Re-inject listeners on navigation
        self._page.on("load", self._on_page_load)

    async def _on_page_load(self, page: Page):
        """Called when a new page loads (navigation)."""
        if not self._active:
            return
        await page.wait_for_timeout(1500)
        await self._take_capture("load", f"Página cargada: {page.url}")
        # Re-inject listeners on the new page
        try:
            await page.expose_function("__docIaNotify", self._on_user_action)
        except Exception:
            pass  # Already exposed
        try:
            await page.evaluate(LISTENER_JS)
        except Exception:
            pass

    async def _on_user_action(self, data_json: str):
        """Callback from the browser when the user interacts with something.
        Uses event coalescing: waits 1.2s after the last event before capturing,
        so rapid sequences (click → modal → toast) produce a single capture
        with the most relevant event type."""
        if not self._active:
            return

        try:
            data = json.loads(data_json)
        except json.JSONDecodeError:
            return

        event_type = data.get("type", "click")
        description = data.get("description", "Acción del usuario")

        # Skip if same description as last captured event (exact duplicate)
        if description == self._last_event_desc:
            return

        # Priority: message > modal > dropdown > form_submit > others
        # Higher priority events replace lower priority pending events
        priority = {
            "message": 5, "modal": 4, "dropdown": 3,
            "form_submit": 2, "select_change": 2, "input_change": 1,
            "click": 0, "load": 0,
        }

        new_priority = priority.get(event_type, 0)

        if self._pending_event:
            old_priority = priority.get(self._pending_event["type"], 0)
            if new_priority >= old_priority:
                self._pending_event = {"type": event_type, "description": description}
        else:
            self._pending_event = {"type": event_type, "description": description}

        # Cancel any pending capture task and restart the wait
        if self._pending_task and not self._pending_task.done():
            self._pending_task.cancel()

        self._pending_task = asyncio.create_task(self._delayed_capture())

    async def _delayed_capture(self):
        """Wait 1.2s for events to settle, then take the capture."""
        try:
            await asyncio.sleep(1.2)
            if not self._active or not self._pending_event:
                return
            event = self._pending_event
            self._pending_event = None
            await self._take_capture(event["type"], event["description"])
        except asyncio.CancelledError:
            pass

    async def _take_capture(self, event_type: str, description: str):
        """Take a screenshot and add to captures list."""
        async with self._capture_lock:
            if not self._active or not self._page:
                return

            self._capture_count += 1
            filename = f"capture_{self._capture_count:03d}_{event_type}.png"
            screenshot_path = os.path.join(self._output_dir, filename)

            try:
                await self._page.screenshot(path=screenshot_path, full_page=True)
                self._last_capture_time = asyncio.get_event_loop().time()
                self._last_event_desc = description

                self._captures.append(
                    RecordingCapture(
                        screenshot_path=screenshot_path,
                        event_type=event_type,
                        description=description,
                        url=self._page.url,
                        timestamp=datetime.now(),
                    )
                )
                logger.info(
                    f"Capture #{self._capture_count}: [{event_type}] {description}"
                )
            except Exception as e:
                logger.warning(f"Failed to take capture: {e}")

    async def manual_capture(self):
        """Take a manual screenshot triggered by the user from the UI."""
        if not self._active or not self._page:
            return
        await self._take_capture("manual", "Captura manual del usuario")

    async def stop(self) -> list[RecordingCapture]:
        """Stop recording and close browser. Returns all captures."""
        self._active = False
        captures = list(self._captures)

        try:
            if self._context:
                await self._context.close()
        except Exception:
            pass
        try:
            if self._browser and self._browser.is_connected():
                await self._browser.close()
        except Exception:
            pass
        try:
            if self._playwright:
                await self._playwright.stop()
        except Exception:
            pass

        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None

        return captures

    async def _resolve_input_selector(self, page: Page, selector: str) -> str:
        """Ensure the selector points to an editable element.
        Tries multiple strategies to find the actual input."""
        try:
            tag = await page.eval_on_selector(
                selector, "el => el.tagName.toLowerCase()"
            )
        except Exception:
            tag = ""

        if tag in {"input", "textarea", "select"}:
            return selector

        # If it's a label, use 'for' attribute
        if tag == "label":
            for_attr = await page.eval_on_selector(
                selector, "el => el.getAttribute('for')"
            )
            if for_attr:
                # Try multiple patterns for the associated input
                for candidate in [
                    f"input[name='{for_attr}']",
                    f"input[id='{for_attr}']",
                    f"input[formcontrolname='{for_attr}']",
                    f"textarea[name='{for_attr}']",
                ]:
                    if await page.locator(candidate).count() > 0:
                        return candidate

        # Try prefixing with 'input'
        input_selector = f"input{selector}"
        if await page.locator(input_selector).count() > 0:
            return input_selector

        # Try finding input child
        child_selector = f"{selector} input, {selector} textarea"
        if await page.locator(child_selector).count() > 0:
            return child_selector

        # Try sibling: label followed by input
        sibling_selector = f"{selector} + input, {selector} ~ input"
        if await page.locator(sibling_selector).count() > 0:
            return sibling_selector

        # Last resort: guess by type based on the selector text
        sel_lower = selector.lower()
        if "password" in sel_lower or "pass" in sel_lower or "clave" in sel_lower:
            if await page.locator("input[type='password']").count() > 0:
                return "input[type='password']"
        if "user" in sel_lower or "email" in sel_lower or "usuario" in sel_lower:
            for candidate in [
                "input[type='email']",
                "input[type='text']",
                "input[name='username']",
                "input[name='email']",
            ]:
                if await page.locator(candidate).count() > 0:
                    return candidate

        logger.warning(f"Could not resolve input for selector '{selector}', using as-is")
        return selector

    async def _authenticate(self, page: Page, auth: AuthConfig):
        await page.goto(auth.login_url, wait_until="networkidle", timeout=30000)

        user_sel = await self._resolve_input_selector(page, auth.username_selector)
        pass_sel = await self._resolve_input_selector(page, auth.password_selector)

        await page.fill(user_sel, auth.username)
        await page.fill(pass_sel, auth.password)

        # Try clicking the submit button; fallback to pressing Enter
        try:
            await page.click(auth.submit_selector, timeout=5000)
        except Exception:
            logger.warning(
                f"Submit selector '{auth.submit_selector}' failed, pressing Enter"
            )
            await page.press(pass_sel, "Enter")

        await page.wait_for_load_state("networkidle")
        await page.wait_for_timeout(2000)


# Global recording session (one at a time)
recording_session = RecordingSession()
