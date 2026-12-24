// What the pages do in the browser. Loaded with `defer` by base.html, so it runs once the page is
// parsed. Functions a template calls from an inline script or handler are plain globals.


// ---------- Times ----------

// A moment in the device's own time zone and as short as it stays clear: the time alone today, with
// the day before it otherwise.
function shortTime(moment, now = new Date()) {
    const time = moment.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    const midnight = (date) => new Date(date.getFullYear(), date.getMonth(), date.getDate());
    // Rounded, because a day with a clock change has 23 or 25 hours.
    const days = Math.round((midnight(moment) - midnight(now)) / 86400000);
    if (days === 0) return time;
    if (days === -1) return `yesterday ${time}`;
    if (days === 1) return `tomorrow ${time}`;
    return `${moment.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })}, ${time}`;
}

// The server writes UTC, since it does not know where the reader is.
function showLocalTimes(root) {
    root.querySelectorAll('time[datetime]').forEach((element) => {
        const moment = new Date(element.dateTime);
        if (Number.isNaN(moment.getTime())) return;
        element.textContent = shortTime(moment);
        element.title = moment.toLocaleString();
    });
}


// ---------- Selecting several ----------

// Tick every row on the page.
function selectAllRows() {
    document.querySelectorAll('.row-select').forEach((box) => { box.checked = true; });
    updateBulkActionButtons();
}

// Show a bulk button only when some checked row qualifies for it. Each row carries its actions'
// conditions as data-* attributes (partials/job_actions.html), because a selection can mix rows in
// every state.
function updateBulkActionButtons() {
    const checked = [...document.querySelectorAll('.row-select:checked')];
    const buttons = {
        cancelable: 'bulk-cancel-btn',
        retriable: 'bulk-retry-btn',
        redownloadable: 'bulk-redownload-btn',
        deletable: 'bulk-delete-btn',
    };
    for (const [condition, id] of Object.entries(buttons)) {
        const button = document.getElementById(id);
        if (button) button.hidden = !checked.some((box) => box.dataset[condition] === '1');
    }

    const files = checked.some((box) => box.dataset.deletable === '1' && box.dataset.hasFiles === '1');
    const deleteButton = document.getElementById('bulk-delete-btn');
    if (deleteButton) deleteButton.textContent = files ? 'Delete files' : 'Remove';

    const count = document.getElementById('bulk-count');
    if (count) count.textContent = checked.length ? `${checked.length} selected` : 'Tick the ones you want';

    // A button for every row beside one for the ticked rows reads as a contradiction.
    document.querySelectorAll('.all-action').forEach((element) => {
        element.hidden = checked.length > 0;
    });
}

// Ask before a bulk delete, in words that fit the checked rows it would act on: files go for good,
// while an entry without one only leaves the list.
function confirmBulkDelete() {
    const files = [...document.querySelectorAll('.row-select:checked[data-deletable="1"]')]
        .some((box) => box.dataset.hasFiles === '1');
    return confirm(files
        ? 'Delete the selected downloads and their files? This cannot be undone.'
        : 'Remove the selected downloads from the list? They have no finished files, and a partial '
          + 'download is deleted.');
}

// Show or hide the checkboxes. The mode sits on the box around the rows, so a refresh of the start
// page does not end it.
function setSelecting(on) {
    document.querySelector('.selectable').classList.toggle('selecting', on);
    if (!on) {
        document.querySelectorAll('.row-select').forEach((box) => { box.checked = false; });
    }
    closeMenus();
    updateBulkActionButtons();
    const next = on ? '.row-select' : '.start-selecting, .menu summary';
    document.querySelector(next)?.focus({ preventScroll: true });
}


// ---------- Menus ----------

function closeMenus(except = null) {
    document.querySelectorAll('.menu[open]').forEach((menu) => {
        if (menu !== except) menu.open = false;
    });
}

document.addEventListener('click', (event) => closeMenus(event.target.closest('.menu')));

document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    const menu = document.querySelector('.menu[open]');
    if (!menu) return;
    const inside = menu.contains(document.activeElement);
    menu.open = false;
    if (inside) menu.querySelector('summary').focus();
});


// ---------- Adding an address ----------

// Pick Video, Playlist or Channel by the pasted address, where the form offers it. Only a change of
// what the address is moves the choice, so one made by hand stays while the rest is typed.
function pickKind(form) {
    const choice = form.elements[form.dataset.kindField];
    const kinds = JSON.parse(form.dataset.kinds).map(([kind, pattern]) => [kind, new RegExp(pattern, 'i')]);
    const find = (address) => kinds.find(([, pattern]) => pattern.test(address.trim()))?.[0];
    let last = find(form.elements.url.value);
    form.elements.url.addEventListener('input', () => {
        const kind = find(form.elements.url.value);
        if (kind && kind !== last) choice.value = kind;
        last = kind;
    });
}

// Answer the click at once and send the form only once.
function answerSubmit(form) {
    const button = form.querySelector('.primary');
    const label = button.textContent;
    form.addEventListener('submit', (event) => {
        if (button.getAttribute('aria-disabled') === 'true') {
            event.preventDefault();
            return;
        }
        button.setAttribute('aria-disabled', 'true');
        button.textContent = form.dataset.busy;
    });
    // Coming back with the browser's Back button shows the page as it was left.
    window.addEventListener('pageshow', () => {
        button.removeAttribute('aria-disabled');
        button.textContent = label;
    });
}


// ---------- Refreshing ----------

// Say that the shown state is old, or take the notice away again.
function showConnection(lost, since) {
    const notice = document.getElementById('connection');
    if (!notice || lost === document.body.classList.contains('offline')) return;
    document.body.classList.toggle('offline', lost);
    notice.hidden = !lost;
    notice.textContent = lost
        ? `No connection since ${shortTime(since)}. What you see is from then. Trying again.`
        : '';
}

// Ends a request that hangs, so the next poll can run. Without it in an old browser, such as
// Safari 15, a request just has no limit.
function timeLimit(ms) {
    return AbortSignal.timeout ? AbortSignal.timeout(ms) : undefined;
}

// Asks `endpoint`?since=<latest> every `interval` ms whether something changed, and calls onUpdate
// with the answer when it did, or every time with alwaysUpdate. onUpdate returns false when it
// could not show the change, which is then asked for again. `limit` is how long one answer may take.
// `isOld`, when set, says of an answer without a change whether the page still shows something else.
class PollingManager {
    constructor(endpoint, interval, onUpdate, alwaysUpdate = false, limit = 10000) {
        this.endpoint = endpoint;
        this.interval = interval;
        this.onUpdate = onUpdate;
        this.alwaysUpdate = alwaysUpdate;
        this.limit = limit;
        this.latestTimestamp = null;
        this.isOld = null;
        this.timer = null;
        this.asking = false;
        this.failures = 0;
        this.lastAnswer = new Date();
    }

    // The state the page was rendered with, so the first poll does not fetch it again.
    setLatestTimestamp(timestamp) {
        this.latestTimestamp = timestamp;
    }

    start() {
        if (this.timer !== null) return;
        this.poll();
        this.timer = setInterval(() => this.poll(), this.interval);
    }

    // One poll at a time. A single failure may be a restart or a phone waking up, so the notice
    // waits for the second. 404 means the download is gone, not the connection.
    async poll() {
        if (this.asking) return;
        this.asking = true;
        try {
            if (await this.ask() === false) throw new Error('the change could not be fetched');
            this.failures = 0;
            this.lastAnswer = new Date();
            showConnection(false);
        } catch (error) {
            console.warn('Polling error:', error);
            this.failures += 1;
            if (this.failures > 1) showConnection(true, this.lastAnswer);
        } finally {
            this.asking = false;
        }
    }

    async ask() {
        const url = new URL(this.endpoint, window.location.origin);
        if (this.latestTimestamp) url.searchParams.set('since', this.latestTimestamp);

        const response = await fetch(url, { cache: 'no-store', signal: timeLimit(this.limit) });
        if (response.status === 404) return true;
        if (!response.ok) throw new Error(`HTTP ${response.status}`);

        const data = await response.json();
        const first = !this.latestTimestamp && data.latest;
        if (data.changed || first || this.alwaysUpdate || this.isOld?.(data)) {
            if (await this.onUpdate(data) === false) return false;
        }
        if (data.latest) this.latestTimestamp = data.latest;
        return true;
    }
}

// Tell a screen reader which downloads finished or stopped since the last refresh; `before` maps
// each download to the group it stood in.
function announceEndings(container, before) {
    const news = [];
    container.querySelectorAll('[data-job]').forEach((row) => {
        const group = before.get(row.dataset.job);
        if (!group || group === row.dataset.group) return;
        const name = row.dataset.name || row.querySelector('a')?.textContent.trim();
        if (row.dataset.group === 'finished') news.push(`${name} finished.`);
        if (row.dataset.group === 'stopped') news.push(`${name} stopped.`);
    });
    if (news.length) document.getElementById('news').textContent = news.join(' ');
}

// Replace what is in `container` with a fresh copy, keeping what the reader is doing: the ticked
// rows, an open menu and the keyboard's place, each found again by its value or id. Returns whether
// there was anything to replace.
function swapSection(container, html) {
    if (container.lastHtml === html) return false;
    container.lastHtml = html;

    const ticked = new Set([...container.querySelectorAll('.row-select:checked')].map((box) => box.value));
    const open = [...container.querySelectorAll('.menu[open]')].map((menu) => menu.id);
    const focused = container.contains(document.activeElement) ? document.activeElement : null;
    const focusedId = focused?.id;
    const groups = new Map(
        [...container.querySelectorAll('[data-job]')].map((row) => [row.dataset.job, row.dataset.group]));

    container.innerHTML = html;

    container.querySelectorAll('.row-select').forEach((box) => { box.checked = ticked.has(box.value); });
    open.forEach((id) => {
        const menu = document.getElementById(id);
        if (menu) menu.open = true;
    });
    if (focused) {
        // What had the focus may be gone, such as Cancel on a download that just finished.
        const target = (focusedId && document.getElementById(focusedId)) || container;
        target.focus({ preventScroll: true });
    }
    showLocalTimes(container);
    updateBulkActionButtons();
    announceEndings(container, groups);
    return true;
}

// Keep the start page's lists current; `latest` is the state they were rendered with.
function followQueue(latest, interval) {
    const container = document.getElementById('queue-content');
    const poller = new PollingManager('/api/queue', interval, async () => {
        const response = await fetch(
            '/api/queue/section', { cache: 'no-store', signal: timeLimit(10000) });
        if (!response.ok) return false;
        swapSection(container, await response.text());
        return true;
    });
    // The free disk space changes without any download.
    poller.isOld = (data) => data.space !== (container.querySelector('[data-space]')?.dataset.space ?? '');
    if (latest) poller.setLatestTimestamp(latest);
    poller.start();
}

// Fetches the Subscriptions page's list itself, since it has no cheap question whether anything
// changed, and stops once no requested check waits.
class CheckPoller extends PollingManager {
    constructor(container, interval) {
        super('/api/subscriptions/section', interval, null);
        this.container = container;
    }

    async ask() {
        const response = await fetch(this.endpoint, { cache: 'no-store', signal: timeLimit(this.limit) });
        if (!response.ok) return false;
        const html = await response.text();
        // A whole page is not the list but a proxy's sign-in, once the session there has ended.
        if (response.redirected || /<!doctype|<html/i.test(html)) return false;
        const waiting = [...this.container.querySelectorAll('[data-asked]')]
            .map((row) => row.dataset.subscription);
        swapSection(this.container, html);
        // Tell a screen reader what became of each check that waited.
        const news = waiting
            .map((id) => this.container.querySelector(`[data-subscription="${id}"]:not([data-asked]) .text`))
            .filter(Boolean)
            .map((text) => text.textContent.replace(/\s+/g, ' ').trim());
        if (news.length) document.getElementById('news').textContent = news.join(' ');
        if (!this.container.querySelector('[data-asked]')) {
            clearInterval(this.timer);
            this.timer = null;
        }
        return true;
    }
}

function followChecks(interval) {
    const container = document.getElementById('subscriptions-content');
    if (container?.querySelector('[data-asked]')) new CheckPoller(container, interval).start();
}


// ---------- Start ----------

showLocalTimes(document);
followChecks(5000);

const addForm = document.getElementById('add-form');
if (addForm) {
    pickKind(addForm);
    answerSubmit(addForm);
}

// A page shown again by the Back button still carries the message it was rendered with, however old.
window.addEventListener('pageshow', (event) => {
    const navigation = performance.getEntriesByType('navigation')[0];
    if (event.persisted || navigation?.type === 'back_forward') {
        document.getElementById('flash-message')?.remove();
    }
});
