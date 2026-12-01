(() => {
  "use strict";

  const pickers = new WeakMap();
  let open = null;

  function makeButton(className, label) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = className;
    if (label) button.setAttribute("aria-label", label);
    return button;
  }

  function dateAtOffset(day, offset) {
    const date = new Date(day + "T00:00:00Z");
    date.setUTCDate(date.getUTCDate() + offset);
    return date.toISOString().slice(0, 10);
  }

  function displayValue(picker) {
    const value = picker.input.value;
    if (picker.value === value) return;
    picker.value = value;
    picker.valueLabel.textContent = value ? value.replaceAll("-", "/") : "选择日期";
    picker.trigger.setAttribute("aria-label", picker.label + "，" + (value || "选择日期"));
  }

  function show(picker) {
    if (open) open.close();
    const {input, trigger, dates} = picker;
    if (trigger.disabled) return;
    const allowed = new Set(dates);
    const months = [...new Set(dates.map(day => day.slice(0, 7)))];
    const years = [...new Set(months.map(month => month.slice(0, 4)))];
    const today = new Intl.DateTimeFormat("sv-SE", {timeZone: "Asia/Shanghai"}).format(new Date());
    let cursor = allowed.has(input.value) ? input.value : dates.at(-1);
    let month = cursor.slice(0, 7);

    const panel = document.createElement("div");
    panel.className = "trading-calendar";
    panel.id = input.id + "-calendar";
    panel.setAttribute("popover", "manual");
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", picker.label);
    const header = document.createElement("header");
    header.className = "trading-calendar-header";
    const previous = makeButton("trading-calendar-nav", "上个月");
    const next = makeButton("trading-calendar-nav", "下个月");
    const chevron = direction => '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="' +
      (direction < 0 ? "m14 6-6 6 6 6" : "m10 6 6 6-6 6") + '"/></svg>';
    previous.innerHTML = chevron(-1);
    next.innerHTML = chevron(1);
    const period = document.createElement("div");
    period.className = "trading-calendar-period";
    const yearSelect = document.createElement("select");
    yearSelect.setAttribute("aria-label", "年份");
    years.forEach(year => yearSelect.add(new Option(year + "年", year)));
    const monthSelect = document.createElement("select");
    monthSelect.setAttribute("aria-label", "月份");
    period.append(yearSelect, monthSelect);
    header.append(previous, period, next);
    const weekdays = document.createElement("div");
    weekdays.className = "trading-calendar-weekdays";
    weekdays.setAttribute("aria-hidden", "true");
    for (const name of "一二三四五六日") {
      const label = document.createElement("span");
      label.textContent = name;
      weekdays.append(label);
    }
    const grid = document.createElement("div");
    grid.className = "trading-calendar-days";
    grid.setAttribute("role", "group");
    panel.append(header, weekdays, grid);
    trigger.after(panel);

    const listeners = new AbortController();
    const events = {signal: listeners.signal};

    function close(restoreFocus = false) {
      listeners.abort();
      panel.remove();
      open = null;
      trigger.setAttribute("aria-expanded", "false");
      trigger.removeAttribute("aria-controls");
      if (restoreFocus && trigger.isConnected) trigger.focus({preventScroll: true});
    }

    function position() {
      const anchor = trigger.getBoundingClientRect();
      if (!anchor.width || anchor.bottom <= 0 || anchor.top >= window.innerHeight) {
        close();
        return;
      }
      const gap = 6, margin = 8;
      const roomAbove = anchor.top - gap - margin;
      const roomBelow = window.innerHeight - anchor.bottom - gap - margin;
      const naturalHeight = panel.scrollHeight + panel.offsetHeight - panel.clientHeight;
      const below = naturalHeight <= roomBelow || roomBelow >= roomAbove;
      panel.style.maxHeight = Math.max(0, below ? roomBelow : roomAbove) + "px";
      const {width, height} = panel.getBoundingClientRect();
      const left = Math.max(margin, Math.min(anchor.left, window.innerWidth - width - margin));
      const top = below ? anchor.bottom + gap : anchor.top - height - gap;
      panel.style.left = left + "px";
      panel.style.top = Math.max(margin, top) + "px";
    }

    function render() {
      const year = month.slice(0, 4);
      previous.disabled = month === months[0];
      next.disabled = month === months.at(-1);
      yearSelect.value = year;
      monthSelect.replaceChildren();
      months.filter(value => value.startsWith(year)).forEach(value => {
        monthSelect.add(new Option(Number(value.slice(5)) + "月", value));
      });
      monthSelect.value = month;
      grid.setAttribute("aria-label", year + "年" + Number(month.slice(5)) + "月");
      const first = month + "-01";
      const startOffset = (new Date(first + "T00:00:00Z").getUTCDay() + 6) % 7;
      const days = document.createDocumentFragment();
      for (let index = 0; index < 42; index++) {
        const day = dateAtOffset(first, index - startOffset);
        const available = allowed.has(day);
        const button = makeButton("trading-calendar-day", day + (available ? "" : "，不可选"));
        button.classList.toggle("is-outside", !day.startsWith(month));
        button.dataset.day = day;
        button.textContent = String(Number(day.slice(8)));
        button.disabled = !available;
        button.tabIndex = day === cursor ? 0 : -1;
        button.setAttribute("aria-pressed", String(day === input.value));
        if (day === today) button.setAttribute("aria-current", "date");
        days.append(button);
      }
      grid.replaceChildren(days);
    }

    function move(day, focusDay = true) {
      cursor = day;
      month = day.slice(0, 7);
      render();
      if (focusDay) grid.querySelector('[tabindex="0"]').focus({preventScroll: true});
    }

    function moveMonth(target, focusDay) {
      if (!target) return;
      const days = dates.filter(day => day.startsWith(target));
      const preferred = target + cursor.slice(7);
      move(days.find(day => day >= preferred) || days.at(-1), focusDay);
    }

    previous.addEventListener("click", () => moveMonth(months[months.indexOf(month) - 1], false));
    next.addEventListener("click", () => moveMonth(months[months.indexOf(month) + 1], false));
    yearSelect.addEventListener("change", () => {
      const available = months.filter(value => value.startsWith(yearSelect.value));
      const preferred = yearSelect.value + month.slice(4);
      moveMonth(available.find(value => value >= preferred) || available.at(-1), false);
    });
    monthSelect.addEventListener("change", () => moveMonth(monthSelect.value, false));
    grid.addEventListener("click", event => {
      const day = event.target.closest("button")?.dataset.day;
      if (!allowed.has(day)) return;
      const changed = input.value !== day;
      input.value = day;
      displayValue(picker);
      close(true);
      if (changed) input.dispatchEvent(new Event("change", {bubbles: true}));
    });
    grid.addEventListener("keydown", event => {
      const index = dates.indexOf(cursor);
      let target;
      switch (event.key) {
        case "ArrowLeft": target = dates[index - 1]; break;
        case "ArrowRight": target = dates[index + 1]; break;
        case "ArrowUp":
        case "ArrowDown": {
          const earlier = event.key === "ArrowUp";
          const weekAway = dateAtOffset(cursor, earlier ? -7 : 7);
          target = earlier ? dates.findLast(day => day <= weekAway) : dates.find(day => day >= weekAway);
          break;
        }
        case "Home": {
          const weekday = (new Date(cursor + "T00:00:00Z").getUTCDay() + 6) % 7;
          const monday = dateAtOffset(cursor, -weekday);
          target = dates.find(day => day >= monday);
          break;
        }
        case "End": {
          const weekday = (new Date(cursor + "T00:00:00Z").getUTCDay() + 6) % 7;
          const sunday = dateAtOffset(cursor, 6 - weekday);
          target = dates.findLast(day => day <= sunday);
          break;
        }
        case "PageUp":
        case "PageDown":
          event.preventDefault();
          moveMonth(months[months.indexOf(month) + (event.key === "PageUp" ? -1 : 1)], true);
          return;
        default: return;
      }
      event.preventDefault();
      if (target) move(target);
    });
    document.addEventListener("keydown", event => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      close(true);
    }, {...events, capture: true});
    function dismissOutside(event) {
      if (!panel.contains(event.target) && !trigger.contains(event.target)) close();
    }
    document.addEventListener("pointerdown", dismissOutside, {...events, capture: true});
    document.addEventListener("focusin", dismissOutside, events);
    document.addEventListener("scroll", position, {...events, capture: true, passive: true});
    window.addEventListener("resize", position, events);
    trigger.closest("dialog")?.addEventListener("close", () => close(), events);
    open = {picker, close};
    trigger.setAttribute("aria-controls", panel.id);
    trigger.setAttribute("aria-expanded", "true");
    render();
    panel.showPopover?.();
    position();
    if (open) grid.querySelector('[tabindex="0"]').focus({preventScroll: true});
  }

  function sync(input, dates) {
    if (open && !open.picker.trigger.isConnected) open.close();
    let picker = pickers.get(input);
    if (!picker) {
      const label = input.getAttribute("aria-label") || input.labels?.[0]?.textContent.trim() || "交易日期";
      const trigger = makeButton("trading-date-trigger");
      trigger.id = input.id + "-trigger";
      trigger.setAttribute("aria-haspopup", "dialog");
      trigger.setAttribute("aria-expanded", "false");
      trigger.innerHTML = '<span></span><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 10h18"/></svg>';
      for (const fieldLabel of Array.from(input.labels || [])) fieldLabel.htmlFor = trigger.id;
      input.hidden = true;
      input.after(trigger);
      picker = {input, trigger, valueLabel: trigger.firstElementChild, label, dates: []};
      pickers.set(input, picker);
      trigger.addEventListener("click", () => {
        if (open?.picker === picker) open.close(true);
        else show(picker);
      });
      trigger.addEventListener("keydown", event => {
        if (event.key === "ArrowDown") {
          event.preventDefault();
          show(picker);
        }
      });
    }
    const {min, max} = input;
    const allowed = [...new Set(dates)].filter(day => (!min || day >= min) && (!max || day <= max)).sort();
    const value = input.value;
    const disabled = input.disabled || !allowed.length;
    if (open?.picker === picker && (disabled || picker.value !== value ||
      picker.dates.length !== allowed.length || picker.dates.some((day, i) => day !== allowed[i]))) {
      open.close(!disabled);
    }
    picker.dates = allowed;
    picker.trigger.disabled = disabled;
    displayValue(picker);
  }

  window.TradingCalendar = {sync};
})();
