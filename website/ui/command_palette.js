import { state } from './state.js';
import { isBeagleVm, profileOf } from './inventory.js';

function commands() {
  const links = Array.from(document.querySelectorAll('#sidebar-nav button[data-panel]'));
  const panels = links.filter(link => !link.hidden && !link.closest('[hidden]')).map(link => ({
    label: link.textContent.trim(), type: 'Bereich', icon: link.querySelector('use')?.getAttribute('href'),
    keywords: link.dataset.panel, run: () => link.click()
  }));
  const machines = state.inventoryUnavailable ? [] : state.inventory.filter(isBeagleVm).map(profileOf).filter(vm => Number(vm.vmid) > 0).map(vm => ({
    label: vm.name || 'VM ' + vm.vmid, type: 'VM ' + vm.vmid, icon: '#i-endpoint', keywords: vm.node || '',
    run: () => { window.location.hash = 'panel=inventory&vmid=' + Number(vm.vmid); }
  }));
  const headings = [...document.querySelectorAll('.panel-section-active :is(.card-head h2, .card-head h3, .overview-card-head h2, .overview-insights > summary, .hardware-details > summary)')];
  const sections = headings.filter(node => node.getClientRects().length && !node.closest('.modal')).map(heading => ({
    label: heading.textContent.trim(), type: 'Auf dieser Seite', icon: '#i-next', keywords: '',
    run() {
      if (heading.tagName === 'SUMMARY') heading.parentElement.open = true;
      else heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
      heading.scrollIntoView({ block: 'center' });
    }
  }));
  return [...panels, ...machines, ...sections,
    { label: 'Farbschema wechseln', type: 'Aktion', icon: '#i-sun', keywords: 'hell dunkel theme', run: () => document.getElementById('toggle-dark-mode').click() },
    { label: 'Daten aktualisieren', type: 'Aktion', icon: '#i-refresh', keywords: 'refresh', run: () => document.getElementById('refresh-all').click() },
    ...[['thinclient', 'Thin Client einrichten'], ['dedicated', 'Dedicated Server einrichten']].map(([intent, label]) => ({
      label, type: 'Bereitstellung', icon: '#i-provision', keywords: 'VM erstellen mieten',
      run: async () => {
        const provisioning = await import('./provisioning.js');
        provisioning.openProvisionModal();
        provisioning.runProvisionQuickIntent(intent, 'prov-modal-', false);
      }
    }))
  ];
}

export function initCommandPalette() {
  const dialog = document.getElementById('command-dialog');
  const input = document.getElementById('command-search');
  const results = document.getElementById('command-results');
  let matches = [];
  let active = 0;

  function select(index) {
    active = index;
    [...results.children].forEach((row, i) => row.setAttribute('aria-selected', String(i === index)));
    if (matches.length) {
      input.setAttribute('aria-activedescendant', 'command-result-' + index);
      results.children[index]?.scrollIntoView({ block: 'nearest' });
    } else {
      input.removeAttribute('aria-activedescendant');
    }
  }

  function render() {
    const words = input.value.toLocaleLowerCase('de').trim().split(/\s+/);
    matches = commands().filter(item => {
      const haystack = [item.label, item.type, item.keywords].join(' ').toLocaleLowerCase('de');
      return words.every(word => haystack.includes(word));
    });
    if (words[0]) {
      const query = words.join(' ');
      matches.sort((a, b) => Number(b.label.toLocaleLowerCase('de').startsWith(query)) - Number(a.label.toLocaleLowerCase('de').startsWith(query)));
    }
    results.replaceChildren();
    matches.forEach((item, index) => {
      const row = document.createElement('li');
      row.id = 'command-result-' + index;
      row.setAttribute('role', 'option');
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('aria-hidden', 'true');
      const use = document.createElementNS(svg.namespaceURI, 'use');
      use.setAttribute('href', item.icon || '#i-next');
      svg.appendChild(use);
      const label = document.createElement('span');
      label.textContent = item.label;
      const type = document.createElement('small');
      type.textContent = item.type;
      row.append(svg, label, type);
      row.addEventListener('click', () => execute(item));
      results.append(row);
    });
    document.getElementById('command-empty').hidden = matches.length > 0;
    select(0);
  }

  function execute(item) {
    dialog.close();
    if (item) Promise.resolve(item.run()).catch(error => console.warn('Schnellsuche:', error));
  }

  function open() {
    if (document.body.classList.contains('auth-only') || document.querySelector('.dialog-front, dialog.modal[open]')) return;
    if (dialog.open) return;
    input.value = '';
    dialog.showModal();
    render();
    input.focus();
  }

  document.getElementById('open-command-palette').addEventListener('click', open);
  document.getElementById('close-command-palette').addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
  input.addEventListener('input', render);
  input.addEventListener('keydown', event => {
    if (!matches.length) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      select(Math.max(0, Math.min(matches.length - 1, active + (event.key === 'ArrowDown' ? 1 : -1))));
    } else if (event.key === 'Enter') {
      event.preventDefault();
      execute(matches[active]);
    }
  });
  document.addEventListener('keydown', event => {
    if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== 'k') return;
    event.preventDefault();
    if (dialog.open) dialog.close();
    else open();
  });
}
