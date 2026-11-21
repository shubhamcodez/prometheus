/**
 * Deterministic oracles for the S5 launch-critical a11y fixture.
 * Product UI is mirrored for keyboard / axe checks; not a live React mount.
 */
(function () {
  const state = {
    sent: false,
    approval: null,
    pinnedMode: "agent",
    composerMode: "agent",
    agentRunning: true,
    taskStatus: "Running",
    taskUncertainty: "May need approval before external effects.",
    sidecarRetries: 0,
    takeoverActive: false,
    setupDismissed: false,
    localPathChosen: false,
  };

  function $(sel, root) {
    return (root || document).querySelector(sel);
  }

  function showSurface(id) {
    document.querySelectorAll("[data-surface]").forEach((el) => {
      const on = el.getAttribute("data-surface") === id;
      el.hidden = !on;
    });
    const nav = document.querySelectorAll("[data-surface-nav]");
    nav.forEach((btn) => {
      btn.setAttribute("aria-current", btn.getAttribute("data-surface-nav") === id ? "true" : "false");
    });
  }

  function announceTask(status, uncertainty) {
    state.taskStatus = status;
    state.taskUncertainty = uncertainty || "";
    const live = $("#task-status-live");
    if (!live) return;
    live.textContent = uncertainty
      ? `Task status: ${status}. Uncertainty: ${uncertainty}`
      : `Task status: ${status}`;
    const chip = $("#task-status-chip");
    if (chip) chip.textContent = status;
  }

  function sendMessage() {
    const input = $("#chat-input");
    const text = (input && input.value ? input.value : "").trim();
    if (!text) return;
    state.sent = true;
    const log = $("#send-oracle");
    if (log) log.textContent = `sent:${text}`;
    if (input) input.value = "";
  }

  function bindComposer() {
    const input = $("#chat-input");
    const send = $("#chat-send");
    if (input) {
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          sendMessage();
        }
      });
    }
    if (send) send.addEventListener("click", sendMessage);
  }

  function bindApprovals() {
    const deny = $("#approval-deny");
    const confirm = $("#approval-confirm");
    if (deny) {
      deny.addEventListener("click", () => {
        state.approval = "deny";
        $("#approval-oracle").textContent = "approval:deny";
        $("#hitl-stack").hidden = true;
      });
    }
    if (confirm) {
      confirm.addEventListener("click", () => {
        state.approval = "confirm";
        $("#approval-oracle").textContent = "approval:confirm";
        $("#hitl-stack").hidden = true;
      });
    }
  }

  function bindModeMenu() {
    const trigger = $("#mode-trigger");
    const list = $("#mode-list");
    const pinned = $("#pinned-mode");
    const refreshPinned = () => {
      if (pinned) pinned.textContent = state.pinnedMode;
      pinned?.setAttribute("data-pinned-mode", state.pinnedMode);
    };
    refreshPinned();
    if (!trigger || !list) return;

    const setOpen = (open) => {
      list.hidden = !open;
      trigger.setAttribute("aria-expanded", open ? "true" : "false");
    };

    trigger.addEventListener("click", () => setOpen(list.hidden));
    trigger.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        setOpen(true);
        const first = list.querySelector('[role="option"]');
        first?.focus();
      }
    });

    list.addEventListener("keydown", (e) => {
      const options = [...list.querySelectorAll('[role="option"]')];
      const at = options.indexOf(document.activeElement);
      if (e.key === "Escape") {
        e.preventDefault();
        setOpen(false);
        trigger.focus();
        return;
      }
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (!options.length) return;
        const step = e.key === "ArrowDown" ? 1 : -1;
        const next =
          at < 0 ? (step > 0 ? 0 : options.length - 1) : (at + step + options.length) % options.length;
        options[next].focus();
      }
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        document.activeElement?.click();
      }
    });

    list.querySelectorAll('[role="option"]').forEach((opt) => {
      opt.addEventListener("click", () => {
        const next = opt.getAttribute("data-mode");
        state.composerMode = next;
        // While an agent run is pinned/running, global mode switch must not
        // silently rewrite the pinned run mode (TC-0485).
        if (!state.agentRunning) state.pinnedMode = next;
        refreshPinned();
        $("#mode-oracle").textContent = `composer:${state.composerMode};pinned:${state.pinnedMode}`;
        setOpen(false);
        trigger.focus();
        trigger.setAttribute(
          "aria-label",
          `Run mode: ${next}. ${state.agentRunning ? "Pinned run mode unchanged while agent running." : "Selected."}`,
        );
      });
    });
  }

  function bindTaskStatus() {
    const btn = $("#task-status-advance");
    if (!btn) return;
    btn.addEventListener("click", () => {
      announceTask("Needs approval", "Exact effect requires Confirm or Deny.");
    });
  }

  function bindSetup() {
    const dialog = $("#setup-dialog");
    const dismiss = $("#setup-dismiss");
    const download = $("#setup-download");
    const form = $("#setup-form");
    if (dismiss) {
      dismiss.addEventListener("click", () => {
        state.setupDismissed = true;
        if (dialog) dialog.hidden = true;
        $("#setup-oracle").textContent = "setup:dismissed";
      });
    }
    if (download) {
      download.addEventListener("click", () => {
        state.localPathChosen = true;
        if (dialog) dialog.hidden = true;
        $("#setup-oracle").textContent = "setup:local-path";
      });
    }
    if (form) {
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        if (dialog) dialog.hidden = true;
        $("#setup-oracle").textContent = "setup:key-saved";
      });
    }
  }

  function bindSidecar() {
    const retry = $("#sidecar-retry");
    if (!retry) return;
    retry.addEventListener("click", () => {
      state.sidecarRetries += 1;
      $("#sidecar-oracle").textContent = `sidecar:retry:${state.sidecarRetries}`;
      const status = $("#sidecar-status");
      if (status) {
        status.textContent =
          state.sidecarRetries >= 1
            ? "Retrying connection to the local sidecar…"
            : "Sidecar unavailable.";
      }
    });
  }

  function bindTakeover() {
    const stop = $("#desktop-takeover-stop");
    const banner = $("#desktop-ownership");
    if (!stop) return;
    stop.addEventListener("click", () => {
      state.takeoverActive = true;
      if (banner) {
        banner.hidden = false;
        banner.textContent = "You have control. Desktop inputs stopped.";
      }
      $("#takeover-oracle").textContent = "takeover:human";
    });
  }

  document.querySelectorAll("[data-surface-nav]").forEach((btn) => {
    btn.addEventListener("click", () => showSurface(btn.getAttribute("data-surface-nav")));
  });

  window.__a11yHarness = {
    state,
    showSurface,
    announceTask,
    reset() {
      state.sent = false;
      state.approval = null;
      state.pinnedMode = "agent";
      state.composerMode = "agent";
      state.agentRunning = true;
      state.sidecarRetries = 0;
      state.takeoverActive = false;
      state.setupDismissed = false;
      state.localPathChosen = false;
      ["#send-oracle", "#approval-oracle", "#mode-oracle", "#setup-oracle", "#sidecar-oracle", "#takeover-oracle"].forEach(
        (sel) => {
          const el = $(sel);
          if (el) el.textContent = "";
        },
      );
      const input = $("#chat-input");
      if (input) input.value = "";
      const hitl = $("#hitl-stack");
      if (hitl) hitl.hidden = false;
      const setup = $("#setup-dialog");
      if (setup) setup.hidden = false;
      announceTask("Running", "May need approval before external effects.");
    },
  };

  bindComposer();
  bindApprovals();
  bindModeMenu();
  bindTaskStatus();
  bindSetup();
  bindSidecar();
  bindTakeover();
  showSurface("composer");
  announceTask(state.taskStatus, state.taskUncertainty);
})();
