const overlays = '.modal:not(dialog), .vm-config-help-modal';
const focusable = 'button:not(:disabled), input:not(:disabled):not([type=hidden]), select:not(:disabled), textarea:not(:disabled), a[href], summary, [tabindex]:not([tabindex="-1"])';

function controls(modal) {
  return [...modal.querySelectorAll(focusable)].filter(node =>
    node.tabIndex >= 0 && node.getClientRects().length && !node.closest('[inert]'));
}

export function initDialogFocus() {
  const stack = [];
  let trigger = null;
  let previousTop = null;

  function sync() {
    const visible = [...document.querySelectorAll(overlays)].filter(node =>
      !node.hidden && node.getClientRects().length);
    const last = stack.at(-1);
    for (let i = stack.length - 1; i >= 0; i--) {
      if (!visible.includes(stack[i].modal)) stack.splice(i, 1);
    }
    for (const modal of visible) {
      if (stack.some(item => item.modal === modal)) continue;
      modal.setAttribute('aria-hidden', 'false');
      stack.push({ modal, trigger });
    }
    const top = stack.at(-1)?.modal;
    if (top === previousTop) return;
    previousTop?.classList.remove('dialog-front');
    previousTop = top;
    top?.classList.add('dialog-front');
    if (last && last.modal !== top && last.trigger?.isConnected && last.trigger.getClientRects().length
      && (!top || top.contains(last.trigger))) {
      last.trigger.focus({ preventScroll: true });
    }
    if (top && !top.contains(document.activeElement)) {
      const first = top.querySelector('#confirm-cancel') || controls(top)[0];
      first?.focus({ preventScroll: true });
    }
  }

  document.addEventListener('click', event => {
    trigger = event.target.closest('button, a[href], input, summary, [tabindex]') || document.activeElement;
  }, true);
  document.addEventListener('keydown', event => {
    trigger = document.activeElement;
    if (document.querySelector('dialog[open]')) return;
    const modal = stack.at(-1)?.modal;
    if (!modal) return;
    if (event.key === 'Escape') {
      const close = controls(modal).find(node => node.matches(
        '#confirm-cancel, button[aria-label^="Schließ"], button[aria-label^="Schliess"], button[id$="-close"], button[id$="-cancel"], button[data-close-cluster-modal], button[data-fleet-modal-close]'));
      if (close) {
        event.preventDefault();
        event.stopImmediatePropagation();
        close.click();
      }
    } else if (event.key === 'Tab') {
      const items = controls(modal);
      if (!items.length) return;
      const inside = items.indexOf(document.activeElement);
      if (inside === -1 || (event.shiftKey ? inside === 0 : inside === items.length - 1)) {
        event.preventDefault();
        items[event.shiftKey ? items.length - 1 : 0].focus();
      }
    }
  }, true);
  const observer = new MutationObserver(records => {
    const changed = records.some(record => {
      if (record.target.matches?.(overlays)) return true;
      return [...record.addedNodes, ...record.removedNodes].some(node =>
        node.nodeType === 1 && (node.matches(overlays) || node.querySelector(overlays)));
    });
    if (changed) sync();
  });
  observer.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['hidden'] });
  sync();
}
