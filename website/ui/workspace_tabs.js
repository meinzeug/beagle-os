// Keep in-progress forms mounted when switching between related tools.
export function bindWorkspaceTabs(workspace) {
  const list = workspace.querySelector('[data-workspace-tabs]');
  const tabs = Array.from(list.querySelectorAll('[role="tab"]'));
  function activate(selected) {
    for (const tab of tabs) {
      const current = tab === selected;
      tab.setAttribute('aria-selected', String(current));
      tab.tabIndex = current ? 0 : -1;
      document.getElementById(tab.getAttribute('aria-controls')).hidden = !current;
    }
  }
  list.addEventListener('click', event => {
    const tab = event.target.closest('[role="tab"]');
    if (tab) activate(tab);
  });
  list.addEventListener('keydown', event => {
    const index = tabs.indexOf(event.target);
    if (index < 0) return;
    let next;
    switch (event.key) {
      case 'ArrowRight': next = (index + 1) % tabs.length; break;
      case 'ArrowLeft': next = (index + tabs.length - 1) % tabs.length; break;
      case 'Home': next = 0; break;
      case 'End': next = tabs.length - 1; break;
      default: return;
    }
    event.preventDefault();
    activate(tabs[next]);
    tabs[next].focus();
  });
}
