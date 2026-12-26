function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function page() {
  return {
    step: location.pathname.replace('/', '') || 'access',
    busy: false,
    error: '',
    steps: [],
    access: { devices: [] },
    daemons: { items: [] },
    scans: { tree: [], egress: [], log: [] },
    synthesis: { nodes: [], edges: [], ha_export: {} },
    house: { areas: [] },
    newShell: { area_id: 'hallway', parent_id: '', name: '', kind: 'furniture' },
    newDevice: { name: '', ip: '', kind: 'proxmox', method: 'ssh', area_id: 'hallway', port: '' },
    showAddDevice: false,
    showAddShell: false,
    dagShowApps: false,
    dragNodeId: null,
    dragNodeKind: null,
    dragNodeName: null,
    dropTargetId: null,
    pendingLink: null,
    edgeSearch: '',
    showAllEdges: false,
    detailNode: null,
    selectedEdgeId: 'P361',
    showAddType: false,
    showAddEdge: false,
    showGraphAdd: false,
    newType: { kind: '', label: '', qid: '', domain: 'product' },
    newEdge: { edge_id: '', label: '', domain: 'structure' },
    graphNode: { area_id: 'hallway', parent_id: '', name: '', kind: 'room', floor_id: 'ground' },
    importStep: '',
    importText: '',
    copiedKey: '',
    unnamedAutos: [],
    showUnnamedAutos: false,
    unnamedRenames: {},
    showOfflineNodes: true,
    spatialEdit: { floor_id: '', polygon_text: '', site_boundary_text: '', footprint_text: '', saving: false },
    addChild: null,

    async init() {
      if (!['access', 'daemons', 'scans', 'synthesize', 'dag', 'house'].includes(this.step)) this.step = 'access';
      await this.loadAll();
    },

    async fetchJson(url, opts) {
      const res = await fetch(url, opts);
      if (!res.ok) {
        let detail = `HTTP ${res.status}`;
        try {
          const body = await res.json();
          if (body && body.detail) detail = body.detail;
        } catch {}
        throw new Error(detail);
      }
      return res.json();
    },

    async loadAll() {
      try {
        const [p, a, d, s, syn, h] = await Promise.all([
          this.fetchJson('/api/progress'),
          this.fetchJson('/api/access'),
          this.fetchJson('/api/daemons'),
          this.fetchJson('/api/scans'),
          this.fetchJson('/api/synthesize'),
          this.fetchJson('/api/house'),
        ]);
        this.steps = p.steps || [];
        this.access = a;
        this.daemons = d;
        this.scans = s;
        this.synthesis = syn;
        this.house = h;
        this.unnamedAutos = syn.unnamed_autos || [];
        if (h.areas && h.areas.length && !h.areas.some(a => a.area_id === this.newShell.area_id)) {
          this.newShell.area_id = h.areas[0].area_id;
        }
        this.error = '';
      } catch (err) {
        this.error = err.message || 'Failed to load data';
      }
    },

    go(k) {
      this.step = k;
      history.replaceState({}, '', '/' + k);
      this.detailNode = null;
      this.pendingLink = null;
      this.addChild = null;
    },

    actionLabel() {
      return {
        access: '▶ Test Connections',
        daemons: '▶ Check Prerequisites',
        scans: '▶ Run Discovery',
        synthesize: '▶ Build Map',
        dag: '↻ Refresh Graph',
        house: '↻ Refresh Oikos',
      }[this.step] || '▶ Run';
    },

    async copyPrompt(key, text) {
      try {
        await navigator.clipboard.writeText(text);
        this.copiedKey = key;
        setTimeout(() => { if (this.copiedKey === key) this.copiedKey = ''; }, 2000);
      } catch {}
    },

    connectPrompt() {
      const devs = (this.access.devices || []).map(d => `- ${d.name} (${d.ip}, method: ${d.method})`).join('\n');
      return `Help me set up access for Atelier-Oikos on my home network.\nDevices in data/access.json:\n${devs}\n\nWalk me through:\n1. Creating ~/.ssh/id_proxmox and copying the public key to each Proxmox host.\n2. Verifying Home Assistant port 8123 and RouterOS reachability.\n3. At the end, output a JSON code block I can paste back into Atelier-Oikos with any updated/added devices:\n\`\`\`json\n{"devices": [{"id": "example", "name": "Example", "ip": "192.168.88.10", "kind": "proxmox", "method": "ssh", "area_id": "hallway"}]}\n\`\`\``;
    },

    preparePrompt() {
      const items = (this.daemons.items || []).map(i => `- ${i.name} (${i.ip}): status=${i.status}, required=${i.required_for_shells}, optional=${i.optional_daemons}`).join('\n');
      return `Help me prepare my devices for Atelier-Oikos discovery.\nCurrent status:\n${items || '(not checked yet)'}\n\nExplain what each requirement means in plain English, give me commands to fix any offline/missing items, and at the end output a JSON code block I can paste back into Atelier-Oikos:\n\`\`\`json\n{"items": [{"device_id": "example", "name": "Example", "ip": "192.168.88.10", "required_for_shells": "SSH", "optional_daemons": "beszel-agent", "detected": [], "status": "ready"}]}\n\`\`\``;
    },

    async applyPromptResponse(stepKey) {
      this.error = '';
      const raw = (this.importText || '').trim();
      if (!raw) return;
      const match = raw.match(/```(?:json)?\s*([\s\S]*?)```/i);
      const jsonText = match ? match[1].trim() : raw;
      let parsed;
      try {
        parsed = JSON.parse(jsonText);
      } catch {
        this.error = 'Could not parse JSON from prompt response. Paste the JSON block from the LLM reply.';
        return;
      }
      const endpoint = stepKey === 'access' ? '/api/access/import' : '/api/daemons/import';
      try {
        await this.fetchJson(endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(parsed),
        });
        this.importText = '';
        this.importStep = '';
        await this.loadAll();
      } catch (err) {
        this.error = err.message || 'Import failed';
      }
    },

    async runCurrentStep() {
      this.busy = true;
      this.error = '';
      try {
        const endpoint = {
          access: '/api/access/check',
          daemons: '/api/daemons/evaluate',
          scans: '/api/scans/run',
          synthesize: '/api/synthesize/run',
          dag: '/api/synthesize/run',
        }[this.step];
        if (endpoint) await this.fetchJson(endpoint, { method: 'POST' });
        await this.loadAll();
      } catch (err) {
        this.error = err.message || 'Step failed';
      } finally {
        this.busy = false;
      }
    },

    async addShell() {
      if (!this.newShell.name.trim()) return;
      this.error = '';
      const id = this.newShell.name.toLowerCase().replace(/[^a-z0-9]+/g, '-') + '-' + Math.random().toString(36).slice(2, 6);
      try {
        await this.fetchJson('/api/house/shell', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...this.newShell, id, parent_id: this.newShell.parent_id.trim() || null }),
        });
        this.newShell.name = '';
        this.showAddShell = false;
        await this.loadAll();
      } catch (err) {
        this.error = err.message || 'Failed to add shell';
      }
    },

    async addDevice() {
      if (!this.newDevice.name.trim() || !this.newDevice.ip.trim()) return;
      this.error = '';
      const id = this.newDevice.name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') + '-' + Math.random().toString(36).slice(2, 6);
      const payload = {
        id,
        name: this.newDevice.name.trim(),
        ip: this.newDevice.ip.trim(),
        kind: this.newDevice.kind,
        method: this.newDevice.method,
        area_id: this.newDevice.area_id,
      };
      if (this.newDevice.port) payload.port = Number(this.newDevice.port);
      try {
        await this.fetchJson('/api/access/device', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        this.newDevice.name = '';
        this.newDevice.ip = '';
        this.newDevice.port = '';
        this.showAddDevice = false;
        await this.loadAll();
      } catch (err) {
        this.error = err.message || 'Failed to add device';
      }
    },

    entityResolutions() {
      const rows = [];
      const scannedIds = new Set((this.scans.tree || []).map(n => n.id));
      const walk = (nodes, roomName) => {
        for (const n of (nodes || [])) {
          if (n.device_ref) {
            rows.push({
              id: n.id,
              name: n.name,
              kind: n.kind,
              room: roomName,
              ref: n.device_ref,
              resolved: scannedIds.has(n.device_ref) || n.device_ref === 'router',
            });
          }
          walk(n.children, roomName);
        }
      };
      for (const a of (this.house.areas || [])) walk(a.shells, a.name);
      return rows;
    },

    allSlotKinds() {
      const base = ['room', 'furniture', 'floor', 'surface', 'container', 'network', 'device', 'workstation', 'iot', 'hypervisor', 'os', 'vm', 'lxc', 'podman', 'docker', 'electrical', 'water'];
      const custom = Object.keys((this.synthesis.rules && this.synthesis.rules.types) || {});
      return [...new Set([...base, ...custom])];
    },

    edgeTargetsFor(kind) {
      const er = (this.synthesis.rules && this.synthesis.rules.edge_rules) || {};
      if (er[kind] && er[kind][this.selectedEdgeId]) return er[kind][this.selectedEdgeId];
      if (this.selectedEdgeId === 'P276' || this.selectedEdgeId === 'P361') {
        const c = (this.synthesis.rules && this.synthesis.rules.containment) || {};
        return c[kind] || [];
      }
      return [];
    },

    async toggleRule(kind, parentKind, currentlyAllowed) {
      this.error = '';
      try {
        const res = await this.fetchJson('/api/schema/rule', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ kind, parent_kind: parentKind, allow: !currentlyAllowed, edge_id: this.selectedEdgeId }),
        });
        if (res.rules) this.synthesis.rules = res.rules;
      } catch (err) {
        this.error = err.message || 'Failed to update rule';
      }
    },

    async addNodeType() {
      if (!this.newType.kind.trim()) return;
      this.error = '';
      try {
        const res = await this.fetchJson('/api/schema/type', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(this.newType),
        });
        if (res.rules) this.synthesis.rules = res.rules;
        this.newType = { kind: '', label: '', qid: '', domain: 'product' };
        this.showAddType = false;
      } catch (err) {
        this.error = err.message || 'Failed to add node type';
      }
    },

    async addEdgeType() {
      if (!this.newEdge.edge_id.trim() || !this.newEdge.label.trim()) return;
      this.error = '';
      try {
        const res = await this.fetchJson('/api/schema/edge', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(this.newEdge),
        });
        if (res.rules) this.synthesis.rules = res.rules;
        this.newEdge = { edge_id: '', label: '', domain: 'structure' };
        this.showAddEdge = false;
      } catch (err) {
        this.error = err.message || 'Failed to add edge type';
      }
    },

    async addGraphNode() {
      if (!this.graphNode.name.trim()) return;
      this.error = '';
      const id = this.graphNode.name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') + '-' + Math.random().toString(36).slice(2, 6);
      try {
        if (this.graphNode.kind === 'room') {
          const res = await this.fetchJson('/api/house/room', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ area_id: id, name: this.graphNode.name.trim(), floor_id: this.graphNode.floor_id || 'ground' }),
          });
          if (res.house) this.house = res.house;
          if (res.synthesis) this.synthesis = res.synthesis;
        } else {
          await this.fetchJson('/api/house/shell', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ area_id: this.graphNode.area_id, parent_id: this.graphNode.parent_id.trim() || null, id, name: this.graphNode.name.trim(), kind: this.graphNode.kind }),
          });
          const syn = await this.fetchJson('/api/synthesize/run', { method: 'POST' });
          this.synthesis = syn;
          await this.loadAll();
        }
        this.graphNode.name = '';
        this.showGraphAdd = false;
      } catch (err) {
        this.error = err.message || 'Failed to add node';
      }
    },

    async renameNodePrompt(n) {
      const next = window.prompt('Name this node:', n.name || '');
      if (!next || !next.trim() || next.trim() === n.name) return;
      this.error = '';
      try {
        const res = await this.fetchJson('/api/node/rename', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ node_id: n.id, name: next.trim() }),
        });
        if (res.house) this.house = res.house;
        if (res.synthesis) this.synthesis = res.synthesis;
      } catch (err) {
        this.error = err.message || 'Failed to rename node';
      }
    },

    openAddChild(n) {
      this.addChild = { parentNode: n, edge: null, kind: '', name: '' };
    },

    childEdgesFor(n) {
      if (!n) return [];
      const edges = (this.synthesis.rules && this.synthesis.rules.edges) || {};
      const er = (this.synthesis.rules && this.synthesis.rules.edge_rules) || {};
      return Object.entries(edges).map(([eid, meta]) => {
        const direction = meta.direction || 'incoming';
        const kinds = new Set();
        if (direction === 'incoming' || direction === 'both') {
          for (const [k, edgeMap] of Object.entries(er)) {
            if ((edgeMap[eid] || []).includes(n.kind)) kinds.add(k);
          }
        }
        if (direction === 'outgoing' || direction === 'both') {
          for (const k of ((er[n.kind] && er[n.kind][eid]) || [])) kinds.add(k);
        }
        const note = typeof meta === 'object' ? (meta.note || meta.bfo || null) : null;
        return kinds.size ? { eid, label: (typeof meta === 'object' ? meta.label : meta) || eid, direction, domain: (typeof meta === 'object' ? meta.domain : null) || 'structure', note, kinds: [...kinds] } : null;
      }).filter(Boolean);
    },

    async createChild() {
      const ac = this.addChild;
      if (!ac || !ac.edge || !ac.kind || !ac.name.trim()) return;
      this.error = '';
      try {
        const res = await this.fetchJson('/api/house/create-child', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ parent_id: ac.parentNode.id, name: ac.name.trim(), kind: ac.kind, edge_type: ac.edge.eid }),
        });
        if (res.house) this.house = res.house;
        if (res.synthesis) { this.synthesis = res.synthesis; this.unnamedAutos = res.synthesis.unnamed_autos || []; }
        this.addChild = null;
      } catch (err) { this.error = err.message || 'Failed to create child node'; }
    },

    async deleteNode(nodeId) {
      if (!window.confirm('Delete this node and all its children?')) return;
      this.error = '';
      try {
        const res = await this.fetchJson(`/api/house/node/${encodeURIComponent(nodeId)}`, { method: 'DELETE' });
        if (res.house) this.house = res.house;
        if (res.synthesis) { this.synthesis = res.synthesis; this.unnamedAutos = res.synthesis.unnamed_autos || []; }
      } catch (err) { this.error = err.message || 'Failed to delete node'; }
    },

    async addConstituents(areaId) {
      this.error = '';
      try {
        const res = await this.fetchJson('/api/house/add-constituents', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ area_id: areaId }),
        });
        if (res.house) this.house = res.house;
        if (res.synthesis) { this.synthesis = res.synthesis; this.unnamedAutos = res.synthesis.unnamed_autos || []; }
      } catch (err) { this.error = err.message || 'Failed to add room constituents'; }
    },

    async saveUnnamedRename(nodeId) {
      const name = (this.unnamedRenames[nodeId] || '').trim();
      if (!name) return;
      this.error = '';
      try {
        const res = await this.fetchJson('/api/node/rename', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ node_id: nodeId, name }),
        });
        if (res.house) this.house = res.house;
        if (res.synthesis) { this.synthesis = res.synthesis; this.unnamedAutos = res.synthesis.unnamed_autos || []; }
        delete this.unnamedRenames[nodeId];
      } catch (err) { this.error = err.message || 'Failed to rename'; }
    },

    nodeProps(n) {
      const SKIP = new Set(['id', 'name', 'kind', 'source', 'x', 'y', 'w', 'h', 'draggable', 'isSlot', 'children', 'device_ref', 'ha_area_id', 'ha_floor_id']);
      return Object.entries(n || {})
        .filter(([k, v]) => !SKIP.has(k) && v !== null && v !== undefined && v !== '')
        .map(([k, v]) => ({ key: k.replace(/_/g, ' '), val: typeof v === 'object' ? JSON.stringify(v) : String(v), warn: k === 'offline_since' }));
    },

    isLongOffline(n) {
      if (!n || !n.offline_since) return false;
      return Date.now() - new Date(n.offline_since).getTime() > 3600000;
    },

    spatialData(nodeId) {
      if (!nodeId) return {};
      const sp = (this.house.spatial || {})[nodeId];
      if (sp) return sp;
      if (nodeId.startsWith('area:')) {
        const area = (this.house.areas || []).find(a => a.area_id === nodeId.slice(5));
        if (area) return { floor_id: area.floor_id };
      }
      if (nodeId === ((this.house.location || {}).id || 'loc-home')) return { site_boundary: (this.house.location || {}).site_boundary || [] };
      if (nodeId === ((this.house.building || {}).id || 'bldg-main')) return { footprint: (this.house.building || {}).footprint || [] };
      return {};
    },

    openSpatialEdit(n) {
      const sp = this.spatialData(n.id);
      this.spatialEdit.floor_id = sp.floor_id || '';
      this.spatialEdit.polygon_text = sp.polygon ? JSON.stringify(sp.polygon, null, 2) : '';
      this.spatialEdit.site_boundary_text = sp.site_boundary ? JSON.stringify(sp.site_boundary, null, 2) : '';
      this.spatialEdit.footprint_text = sp.footprint ? JSON.stringify(sp.footprint, null, 2) : '';
      this.spatialEdit.saving = false;
    },

    async saveSpatial(nodeId) {
      this.spatialEdit.saving = true;
      this.error = '';
      const body = { node_id: nodeId };
      if (this.spatialEdit.floor_id) body.floor_id = this.spatialEdit.floor_id;
      if (this.spatialEdit.polygon_text.trim()) {
        try { body.polygon = JSON.parse(this.spatialEdit.polygon_text); } catch { this.error = 'Invalid polygon JSON'; this.spatialEdit.saving = false; return; }
      }
      if (this.spatialEdit.site_boundary_text.trim()) {
        try { body.site_boundary = JSON.parse(this.spatialEdit.site_boundary_text); } catch { this.error = 'Invalid site boundary JSON'; this.spatialEdit.saving = false; return; }
      }
      if (this.spatialEdit.footprint_text.trim()) {
        try { body.footprint = JSON.parse(this.spatialEdit.footprint_text); } catch { this.error = 'Invalid footprint JSON'; this.spatialEdit.saving = false; return; }
      }
      try {
        const res = await this.fetchJson('/api/house/spatial', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        if (res.house) this.house = res.house;
        if (res.synthesis) this.synthesis = res.synthesis;
      } catch (err) { this.error = err.message || 'Failed to save spatial data'; }
      this.spatialEdit.saving = false;
    },

    domainStyle(domain) {
      const map = {
        structure: { card: 'border-[#2d3148] bg-[#13151f]', badge: 'bg-[#1a1d27] text-slate-300', stroke: '#64748b' },
        network: { card: 'border-cyan-700/60 bg-cyan-950/30', badge: 'bg-cyan-950 text-cyan-300', stroke: '#22d3ee' },
        electrical: { card: 'border-amber-600/60 bg-amber-950/30', badge: 'bg-amber-950 text-amber-300', stroke: '#f59e0b' },
        water: { card: 'border-sky-500/60 bg-sky-950/40', badge: 'bg-sky-950 text-sky-300', stroke: '#38bdf8' },
        compute: { card: 'border-emerald-700/60 bg-emerald-950/30', badge: 'bg-emerald-950 text-emerald-300', stroke: '#34d399' },
        product: { card: 'border-indigo-500/60 bg-indigo-950/30', badge: 'bg-indigo-950 text-indigo-300', stroke: '#818cf8' },
      };
      return map[domain] || map.product;
    },

    nodeStyle(kind) {
      const types = (this.synthesis.rules && this.synthesis.rules.types) || {};
      if (types[kind] && types[kind].domain) return this.domainStyle(types[kind].domain);
      if (['location', 'building', 'room', 'furniture', 'floor', 'surface'].includes(kind)) return this.domainStyle('structure');
      if (['router', 'network', 'switch', 'ap', 'lan_device', 'workstation', 'iot'].includes(kind)) return this.domainStyle('network');
      if (['electrical', 'power', 'ups', 'pdu'].includes(kind)) return this.domainStyle('electrical');
      if (['water', 'plumbing', 'pipe', 'valve'].includes(kind)) return this.domainStyle('water');
      if (['hypervisor', 'os', 'lxc', 'vm', 'podman', 'docker', 'app'].includes(kind)) return this.domainStyle('compute');
      return this.domainStyle('product');
    },

    edgeMeta(edgeType) {
      const edges = (this.synthesis.rules && this.synthesis.rules.edges) || {};
      const meta = edges[edgeType];
      if (meta && typeof meta === 'object') return meta;
      if (edgeType === 'power') return { label: 'powered by', domain: 'electrical' };
      if (edgeType === 'ethernet' || edgeType === 'egress') return { label: edgeType, domain: 'network' };
      if (edgeType === 'water') return { label: 'water', domain: 'water' };
      return { label: edgeType, domain: 'structure' };
    },

    onDragStart(n, e) {
      if (e && e.dataTransfer) {
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', n.id);
      }
      requestAnimationFrame(() => {
        this.dragNodeId = n.id;
        this.dragNodeKind = n.kind;
        this.dragNodeName = n.name;
      });
    },

    allowedEdgesBetween(aKind, bKind) {
      const edges = (this.synthesis.rules && this.synthesis.rules.edges) || {};
      const er = ((this.synthesis.rules && this.synthesis.rules.edge_rules) || {})[aKind] || {};
      return Object.entries(edges)
        .filter(([eid]) => (er[eid] || []).includes(bKind))
        .map(([eid, meta]) => ({ eid, label: (meta && meta.label) || String(meta) }));
    },

    existingEdgesBetween(aId, bId) {
      return (this.synthesis.edges || [])
        .filter(e => (e.a === aId && e.b === bId) || (e.a === bId && e.b === aId))
        .map(e => `${e.a === aId ? '→' : '←'} ${e.type} (${this.edgeMeta(e.type).label})`);
    },

    filteredAllEdges() {
      const edges = (this.synthesis.rules && this.synthesis.rules.edges) || {};
      const q = (this.edgeSearch || '').trim().toLowerCase();
      return Object.entries(edges)
        .map(([eid, meta]) => ({ eid, label: (meta && meta.label) || String(meta) }))
        .filter(ed => !q || ed.eid.toLowerCase().includes(q) || ed.label.toLowerCase().includes(q));
    },

    async onDropSlot(target) {
      const nodeId = this.dragNodeId;
      const nodeKind = this.dragNodeKind;
      const nodeName = this.dragNodeName || nodeId;
      this.dragNodeId = null;
      this.dragNodeKind = null;
      this.dragNodeName = null;
      this.dropTargetId = null;
      if (!nodeId || nodeId === target.id) return;
      const allowed = this.allowedEdgesBetween(nodeKind, target.kind);
      const existing = this.existingEdgesBetween(nodeId, target.id);
      this.edgeSearch = '';
      this.showAllEdges = false;
      this.pendingLink = {
        a: nodeId,
        b: target.id,
        aKind: nodeKind,
        bKind: target.kind,
        aName: nodeName,
        bName: target.name || target.id,
        allowed,
        existing,
      };
    },

    async confirmPendingLink(edgeType, allowFirst = false) {
      if (!this.pendingLink) return;
      const { a, b, aKind, bKind } = this.pendingLink;
      this.pendingLink = null;
      this.error = '';
      try {
        if (allowFirst) {
          const r = await this.fetchJson('/api/schema/rule', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ kind: aKind, parent_kind: bKind, allow: true, edge_id: edgeType }),
          });
          if (r.rules) this.synthesis.rules = r.rules;
        }
        const isFixedAnchor = ['location', 'building'].includes(aKind);
        const isContainment = !isFixedAnchor && (edgeType === 'P276' || edgeType === 'P361');
        const endpoint = isContainment ? '/api/house/move' : '/api/house/link';
        const body = isContainment ? { node_id: a, target_parent_id: b } : { a, b, type: edgeType };
        const res = await this.fetchJson(endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        if (res.house) this.house = res.house;
        if (res.synthesis) this.synthesis = res.synthesis;
        const p = await this.fetchJson('/api/progress');
        this.steps = p.steps || [];
      } catch (err) {
        this.error = err.message || 'Action failed';
      }
    },

    async removeLink(a, b, type) {
      this.error = '';
      try {
        const res = await this.fetchJson(`/api/house/link?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}&type=${encodeURIComponent(type)}`, { method: 'DELETE' });
        if (res.house) this.house = res.house;
        if (res.synthesis) this.synthesis = res.synthesis;
      } catch (err) {
        this.error = err.message || 'Failed to remove link';
      }
    },

    areaInsights(area) {
      const links = this.house.links || [];
      const scannedByRef = {};
      for (const n of (this.scans.tree || [])) {
        scannedByRef[n.id] = n;
        for (const c of (n.children || [])) scannedByRef[c.id] = c;
      }
      const accById = Object.fromEntries((this.access.devices || []).map(d => [d.id, d]));
      const needsPowerNet = new Set(['device', 'workstation', 'iot', 'router', 'switch', 'ap']);
      const gaps = [];
      const details = [];
      const nodeIds = new Set([`area:${area.area_id}`]);

      const walk = (nodes) => {
        for (const n of (nodes || [])) {
          nodeIds.add(n.id);
          if (needsPowerNet.has(n.kind)) {
            const hasPower = links.some(l => (l.type === 'power' || l.type === 'P2283') && (l.a === n.id || l.b === n.id));
            const hasNet = links.some(l => (l.type === 'ethernet' || l.type === 'P2789') && (l.a === n.id || l.b === n.id));
            const ref = accById[n.device_ref] || scannedByRef[n.device_ref] || scannedByRef[n.id];
            const info = ref ? [ref.ip, ref.mac].filter(Boolean).join(' · ') : '';
            if (info) details.push(`${n.name}: ${info}`);
            if (!hasPower) gaps.push(`${n.name} needs power link`);
            if (!hasNet) gaps.push(`${n.name} needs network link`);
          }
          walk(n.children);
        }
      };
      walk(area.shells);
      const roomLinks = links.filter(l => nodeIds.has(l.a) || nodeIds.has(l.b));
      return { gaps, details, roomLinks };
    },

    dagLayout() {
      const hiddenKinds = new Set(['internet', 'egress']);
      if (!this.dagShowApps) {
        for (const k of ['lxc', 'podman', 'docker', 'container', 'app']) hiddenKinds.add(k);
      }
      const nodes = (this.synthesis.nodes || [])
        .filter(n => !hiddenKinds.has(n.kind))
        .filter(n => this.showOfflineNodes || !this.isLongOffline(n));
      const byId = Object.fromEntries(nodes.map(n => [n.id, n]));
      const edges = (this.synthesis.edges || []).filter(e => byId[e.a] && byId[e.b]);

      const children = {};
      const inDeg = {};
      for (const n of nodes) { children[n.id] = []; inDeg[n.id] = 0; }
      for (const e of edges) {
        if (e.type === 'contains') { children[e.a].push(e.b); inDeg[e.b]++; }
      }

      const layer = {};
      const queue = nodes.filter(n => inDeg[n.id] === 0).map(n => n.id);
      for (const id of queue) layer[id] = 0;
      let head = 0;
      while (head < queue.length && head < nodes.length * 4) {
        const u = queue[head++];
        for (const v of children[u]) {
          const next = (layer[u] || 0) + 1;
          if ((layer[v] || 0) < next) {
            layer[v] = next;
            queue.push(v);
          }
        }
      }
      for (const n of nodes) { if (layer[n.id] === undefined) layer[n.id] = 0; }

      const rows = {};
      for (const n of nodes) {
        const l = layer[n.id];
        (rows[l] = rows[l] || []).push(n);
      }

      const nodeW = 168, nodeH = 104, colGap = 14, rowGap = 136, pad = 20;
      const positioned = [];
      const posById = {};
      let maxW = 720;
      const rowKeys = Object.keys(rows).map(Number).sort((a, b) => a - b);
      for (const l of rowKeys) {
        rows[l].forEach((n, idx) => {
          const x = pad + idx * (nodeW + colGap);
          const y = pad + l * rowGap;
          const item = { ...n, x, y, w: nodeW, h: nodeH };
          positioned.push(item);
          posById[n.id] = item;
          if (x + nodeW + pad > maxW) maxW = x + nodeW + pad;
        });
      }

      const paths = edges.map(e => {
        const a = posById[e.a], b = posById[e.b];
        const x1 = a.x + a.w / 2, y1 = a.y + a.h;
        const x2 = b.x + b.w / 2, y2 = b.y;
        const cy = (y1 + y2) / 2;
        return { d: `M ${x1} ${y1} C ${x1} ${cy}, ${x2} ${cy}, ${x2} ${y2}`, mx: (x1 + x2) / 2, my: cy, type: e.type };
      });

      const height = Math.max(320, (rowKeys.length ? (rowKeys[rowKeys.length - 1] + 1) * rowGap : 1) + pad);
      return { nodes: positioned, paths, width: maxW, height };
    },

    svgPathsHtml(paths) {
      return (paths || []).map(p => {
        const meta = this.edgeMeta(p.type);
        const stroke = this.domainStyle(meta.domain).stroke;
        const dash = p.type !== 'contains' ? ' stroke-dasharray="4 3"' : '';
        const label = p.type === 'contains' ? 'contains' : `${p.type} · ${meta.label}`;
        return `<path d="${p.d}" fill="none" stroke="${stroke}"${dash} stroke-width="1.5" marker-end="url(#dag-arrow)"></path>` +
               `<text x="${p.mx}" y="${p.my - 3}" text-anchor="middle" fill="${stroke}" font-size="9" font-family="monospace">${esc(label)}</text>`;
      }).join('');
    },

    renderShellsHtml(nodes) {
      if (!nodes || !nodes.length) return '<div class="text-xs text-slate-500">Empty — add furniture, surfaces, or devices.</div>';
      return nodes.map(n => {
        const st = this.nodeStyle(n.kind);
        return `
        <div class="rounded-lg border ${st.card} p-2.5">
          <div class="flex items-center gap-2 mb-1">
            <span class="text-xs font-semibold text-white">${esc(n.name)}</span>
            <span class="text-[9px] font-mono px-1.5 py-0.5 rounded ${st.badge} uppercase">${esc(n.kind)}</span>
            <span class="text-[9px] font-mono text-slate-500 ml-auto">${esc(n.id)}</span>
          </div>
          ${(n.children && n.children.length) ? `<div class="pl-3 mt-1.5 space-y-1.5 border-l border-[#2d3148]">${this.renderShellsHtml(n.children)}</div>` : ''}
        </div>
      `;
      }).join('');
    },
  };
}
