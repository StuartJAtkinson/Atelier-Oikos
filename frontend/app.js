function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function page() {
  return {
    step: location.pathname.replace('/', '') || 'access',
    busy: false,
    steps: [],
    access: { devices: [] },
    daemons: { items: [] },
    scans: { tree: [], ingress: [], log: [] },
    synthesis: { nodes: [], edges: [], ha_export: {} },
    house: { areas: [] },
    newShell: { area_id: 'server_cupboard', parent_id: '', name: '', kind: 'furniture' },

    async init() {
      if (!['access', 'daemons', 'scans', 'synthesize', 'dag', 'house'].includes(this.step)) this.step = 'access';
      await this.loadAll();
    },

    async loadAll() {
      const [p, a, d, s, syn, h] = await Promise.all([
        fetch('/api/progress').then(r => r.json()),
        fetch('/api/access').then(r => r.json()),
        fetch('/api/daemons').then(r => r.json()),
        fetch('/api/scans').then(r => r.json()),
        fetch('/api/synthesize').then(r => r.json()),
        fetch('/api/house').then(r => r.json()),
      ]);
      this.steps = p.steps || [];
      this.access = a;
      this.daemons = d;
      this.scans = s;
      this.synthesis = syn;
      this.house = h;
    },

    go(k) {
      this.step = k;
      history.replaceState({}, '', '/' + k);
    },

    actionLabel() {
      return {
        access: '▶ Check Access',
        daemons: '▶ Evaluate Daemons',
        scans: '▶ Run Scans',
        synthesize: '▶ Synthesize Overlay',
        dag: '↻ Refresh DAG',
        house: '↻ Refresh House',
      }[this.step] || '▶ Run';
    },

    async runCurrentStep() {
      this.busy = true;
      try {
        const endpoint = {
          access: '/api/access/check',
          daemons: '/api/daemons/evaluate',
          scans: '/api/scans/run',
          synthesize: '/api/synthesize/run',
          dag: '/api/synthesize/run',
        }[this.step];
        if (endpoint) await fetch(endpoint, { method: 'POST' });
        await this.loadAll();
      } finally {
        this.busy = false;
      }
    },

    async addShell() {
      if (!this.newShell.name.trim()) return;
      const id = this.newShell.name.toLowerCase().replace(/[^a-z0-9]+/g, '-') + '-' + Math.random().toString(36).slice(2, 6);
      await fetch('/api/house/shell', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...this.newShell, id, parent_id: this.newShell.parent_id.trim() || null }),
      });
      this.newShell.name = '';
      await this.loadAll();
    },

    renderShellsHtml(nodes) {
      if (!nodes || !nodes.length) return '<div class="text-xs text-slate-500">Empty — add furniture, surfaces, or devices.</div>';
      return nodes.map(n => `
        <div class="rounded-lg border border-[#2d3148] bg-[#0d0f18] p-2.5">
          <div class="flex items-center gap-2 mb-1">
            <span class="text-xs font-semibold text-white">${esc(n.name)}</span>
            <span class="text-[9px] font-mono px-1.5 py-0.5 rounded bg-[#1a1d27] text-cyan-300 uppercase">${esc(n.kind)}</span>
            <span class="text-[9px] font-mono text-slate-500 ml-auto">${esc(n.id)}</span>
          </div>
          ${(n.children && n.children.length) ? `<div class="pl-3 mt-1.5 space-y-1.5 border-l border-[#2d3148]">${this.renderShellsHtml(n.children)}</div>` : ''}
        </div>
      `).join('');
    },
  };
}
