function floorPlan() {
  const copy = value => JSON.parse(JSON.stringify(value));
  const rectangle = (x, y, w, h) => [{x, y}, {x: x+w, y}, {x: x+w, y: y+h}, {x, y: y+h}];
  const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
  const lockedAxis = (a, b) => a.x === b.x ? 'x' : a.y === b.y ? 'y' : null;
  const doorWidth = 44; // Nominal single-leaf symbol in sketch units, not a surveyed width.
  function cut(polygon, axis, at) {
    const low = [], high = [], hits = [];
    for (let i = 0; i < polygon.length; i++) {
      const a = polygon[i], b = polygon[(i+1) % polygon.length];
      const da = a[axis] - at, db = b[axis] - at;
      if (da === 0 && db === 0) return null;
      if (da <= 0) low.push(a);
      if (da >= 0) high.push(a);
      if (da === 0) hits.push(a);
      if (da * db < 0) {
        const t = da / (da - db);
        const p = {x: a.x + (b.x-a.x)*t, y: a.y + (b.y-a.y)*t, [axis]: at};
        low.push(p); high.push(p); hits.push(p);
      }
    }
    // shortcut: only single chords; upgrade to polygon subdivision for multiple crossings.
    if (hits.length !== 2 || low.length < 3 || high.length < 3 || Math.hypot(hits[0].x-hits[1].x, hits[0].y-hits[1].y) < 20) return null;
    return {low, high, hits};
  }
  function regionsOf(plan) {
    const regions = {outline: plan.outline};
    for (const [id, polygon] of Object.entries(plan.shapes)) if (id.startsWith('area:')) regions[id] = polygon;
    const walls = [];
    for (const wall of plan.partitions) {
      const split = regions[wall.host] && cut(regions[wall.host], wall.axis, wall.at);
      if (!split) return {regions, walls, valid: false};
      regions[wall.room_id] = split[wall.side];
      regions[wall.host] = split[wall.side === 'low' ? 'high' : 'low'];
      walls.push({...wall, hits: split.hits});
    }
    return {regions, walls, valid: true};
  }
  return {
    storey: '', plan: null, selected: 'outline', selectedEdge: null, selectedCorner: null, mode: '', drag: null, doorPreview: null,
    snap: null, placementPreview: null,
    creating: false, savingPlan: false, deletingRoom: false, draftName: '', draftKind: 'room', draftRoom: '',
    showStoreyForm: false, storeyName: '', storeyLevel: '',

    get planStoreys() {
      return [...(this.house.floors || [])].sort((a, b) => (a.level ?? Infinity) - (b.level ?? Infinity));
    },
    get planRooms() {
      return (this.house.areas || []).filter(room => room.floor_id === this.storey);
    },
    get entranceOnStorey() {
      return this.planRooms.some(room => room.area_id === this.house.building?.main_entrance?.area_id);
    },
    get placementNodes() {
      const items = [];
      const furnitureKinds = new Set(['furniture', ...Object.keys(this.synthesis.rules?.furniture_slot_rules || {})]);
      const slotKinds = new Set(['surface', 'shelf', 'drawer', 'clothes_rail', 'container']);
      const walk = (nodes, room, parent, parentKind) => {
        for (const node of nodes || []) {
          if (node.role === 'room_floor' || node.id === `${room.area_id}-floor-sfc`) continue;
          if (node.role === 'furniture_slot' || (furnitureKinds.has(parentKind) && slotKinds.has(node.kind))) continue;
          items.push({id: node.id, name: node.name, room: room.name, area_id: room.area_id, kind: node.kind, parent, children: node.children || []});
          walk(node.children, room, node.id, node.kind);
        }
      };
      for (const room of this.planRooms) {
        const id = `area:${room.area_id}`;
        items.push({id, name: room.name, kind: 'room'});
        walk(room.shells, room, id, 'room');
      }
      return items;
    },
    get selectedFurniture() {
      const node = this.placementNodes.find(n => n.id === this.selected);
      const furnitureKinds = new Set(['furniture', ...Object.keys(this.synthesis.rules?.furniture_slot_rules || {})]);
      return node && furnitureKinds.has(node.kind) ? node : null;
    },
    get selectedFurnitureRule() {
      const f = this.selectedFurniture;
      if (!f) return null;
      return this.synthesis.rules?.furniture_slot_rules?.[f.kind] || {
        required: [], allowed: ['surface', 'shelf', 'drawer', 'clothes_rail', 'container'],
      };
    },
    get selectedFurnitureSlots() {
      const f = this.selectedFurniture;
      if (!f) return [];
      const slotKinds = new Set(['surface', 'shelf', 'drawer', 'clothes_rail', 'container']);
      return (f.children || []).filter(c => c.role === 'furniture_slot' || slotKinds.has(c.kind));
    },
    slotSummary(node) {
      const slotKinds = new Set(['surface', 'shelf', 'drawer', 'clothes_rail', 'container']);
      const counts = {};
      for (const c of node.children || []) {
        if (c.role === 'furniture_slot' || slotKinds.has(c.kind)) counts[c.kind] = (counts[c.kind] || 0) + 1;
      }
      const names = {clothes_rail: 'rail', shelf: 'shelf', drawer: 'drawer', container: 'box', surface: 'top'};
      return Object.entries(counts).map(([k, n]) => `${n} ${names[k] || k}${n > 1 ? 's' : ''}`).join(' · ');
    },
    async addFurnitureSlot(slotKind) {
      const f = this.selectedFurniture;
      if (!f || this.creating) return;
      this.creating = true;
      this.error = '';
      const label = this.synthesis.rules?.types?.[slotKind]?.label || slotKind;
      const count = (f.children || []).filter(c => c.kind === slotKind).length + 1;
      const id = `${f.id}-${slotKind}-${Math.random().toString(36).slice(2, 6)}`;
      try {
        this.house = await this.fetchJson('/api/house/shell', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({id, name: `${label} ${count}`, area_id: f.area_id, parent_id: f.id, kind: slotKind}),
        });
        this.synthesis = await this.fetchJson('/api/synthesize/run', {method: 'POST'});
        await this.loadGuide();
      } catch (err) { this.error = err.message; }
      finally { this.creating = false; }
    },
    async removeFurnitureSlot(slotId) {
      this.error = '';
      try {
        await this.deleteNode(slotId, 'Remove this furniture slot and anything placed inside it?');
        await this.loadGuide();
      } catch (err) { this.error = err.message; }
    },
    async reclassifySelected(kind) {
      const f = this.selectedFurniture;
      if (!f || !kind || kind === f.kind || this.creating) return;
      this.creating = true;
      this.error = '';
      try {
        const res = await this.fetchJson(`/api/house/node/${encodeURIComponent(f.id)}/kind`, {
          method: 'PUT', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({kind}),
        });
        this.house = res.house;
        this.synthesis = res.synthesis;
        await this.loadGuide();
      } catch (err) { this.error = err.message; }
      finally { this.creating = false; }
    },
    get selectedOutline() {
      return this.plan ? (this.selected === 'outline' ? this.plan.outline : this.plan.shapes[this.selected] || []) : [];
    },
    get canUseRemainder() {
      return this.mode === 'place' && this.selected.startsWith('area:') && !this.plan.remainder_room
        && this.plan.partitions.some(wall => wall.host === 'outline');
    },
    isPlaced(id) {
      return Boolean(this.plan?.shapes[id] || this.plan?.remainder_room === id || this.plan?.partitions.some(wall => wall.room_id === id));
    },
    get placedDoor() { return this.entranceOnStorey && this.plan?.entrance; },
    get cornerIsFree() { return (this.plan?.free_corners?.[this.selected] || []).includes(this.selectedCorner); },
    doorSymbol({edge, offset}, preview = false) {
      const a = this.plan.outline[edge], b = this.plan.outline[(edge+1) % this.plan.outline.length];
      if (!a || !b) return '';
      const dx = b.x-a.x, dy = b.y-a.y, length = Math.hypot(dx, dy);
      const half = doorWidth/2;
      const fitted = length >= doorWidth;
      const t = fitted ? clamp(offset, half/length, 1-half/length) : .5;
      const x = a.x+dx*t, y = a.y+dy*t;
      const angle = Math.atan2(dy, dx)*180/Math.PI;
      const clockwise = this.plan.outline.reduce((sum, p, i, pts) => {
        const next = pts[(i+1)%pts.length];
        return sum+p.x*next.y-next.x*p.y;
      }, 0) >= 0;
      const color = fitted ? '#fbbf24' : '#fb7185';
      return `<g data-door="${preview ? 'preview' : 'placed'}" opacity="${preview ? .65 : 1}" pointer-events="none">
        <g transform="translate(${x} ${y}) rotate(${angle}) scale(1 ${clockwise ? 1 : -1})" fill="none" stroke="${color}">
          ${fitted ? `<path d="M-${half} 0 H${half}" stroke="#0d0f18" stroke-width="7"/>
          <path d="M-${half} 0 V${doorWidth} M${half} 0 A${doorWidth} ${doorWidth} 0 0 1 -${half} ${doorWidth}" stroke-width="2" ${preview ? 'stroke-dasharray="4 3"' : ''}/>` : '<circle r="6" stroke-width="3"/>'}
        </g>
        <text x="${x}" y="${Math.max(17, y-13)}" fill="${color}" font-size="15" text-anchor="middle">${preview ? 'Single door preview' : fitted ? 'Front door' : 'Front door: wall too short'}</text>
      </g>`;
    },
    openPlan(id) {
      this.storey = id;
      const saved = this.planStoreys.find(f => f.floor_id === id)?.plan;
      this.plan = saved ? copy(saved) : {outline: rectangle(180, 105, 640, 470), shapes: {}, entrance: null};
      this.plan.free_corners ||= {};
      this.plan.partitions ||= [];
      this.plan.remainder_room ||= null;
      for (const id of Object.keys(this.plan.shapes)) if (!this.placementNodes.some(node => node.id === id)) {
        delete this.plan.shapes[id];
        delete this.plan.free_corners[id];
      }
      if (!this.entranceOnStorey) this.plan.entrance = null;
      const rooms = new Set(this.planRooms.map(room => `area:${room.area_id}`));
      const hosts = new Set(['outline', ...Object.keys(this.plan.shapes).filter(id => rooms.has(id))]);
      this.plan.partitions = this.plan.partitions.filter(wall => {
        if (!rooms.has(wall.room_id) || !hosts.has(wall.host)) return false;
        hosts.add(wall.room_id);
        return true;
      });
      if (!rooms.has(this.plan.remainder_room) || !this.plan.partitions.some(wall => wall.host === 'outline')) this.plan.remainder_room = null;
      this.draftRoom = this.planRooms[0]?.area_id || '';
      this.planDirty = false;
      this.selectPlacement('outline');
    },
    selectPlacement(id) {
      this.selected = id;
      this.selectedEdge = null;
      this.selectedCorner = null;
      this.doorPreview = null;
      this.snap = null;
      this.placementPreview = null;
      this.mode = id === 'outline' || this.isPlaced(id) ? '' : 'place';
    },
    choosePlacement(id) {
      if (this.selected === id && this.mode === 'place') this.cancelPlacement();
      else this.selectPlacement(id);
    },
    cancelPlacement() {
      this.mode = '';
      this.doorPreview = null;
      this.cancelPlanDrag();
    },
    async deleteSelectedRoom() {
      if (this.planDirty || this.savingPlan || this.creating || this.deletingRoom) return;
      const room = this.placementNodes.find(node => node.id === this.selected && node.kind === 'room');
      if (!room) return;
      this.deletingRoom = true;
      this.cancelPlacement();
      try {
        if (!await this.deleteNode(room.id, `Delete ${room.name} and its contents from House? Rooms that depend on its shared walls will become unplaced.`)) return;
        this.openPlan(this.storey);
        this.entrance = {area_id: '', label: '', ...this.house.building?.main_entrance};
        this.steps = (await this.fetchJson('/api/progress')).steps || [];
        await this.loadGuide();
      } catch (err) { this.error = err.message; }
      finally { this.deletingRoom = false; }
    },
    points(polygon) { return polygon.map(p => `${p.x},${p.y}`).join(' '); },
    center(polygon) {
      return {x: polygon.reduce((sum, p) => sum+p.x, 0)/polygon.length, y: polygon.reduce((sum, p) => sum+p.y, 0)/polygon.length};
    },
    canvasPoint(event) {
      const svg = this.$refs.planCanvas;
      return new DOMPoint(event.clientX, event.clientY).matrixTransform(svg.getScreenCTM().inverse());
    },
    planLabel(node, polygon, preview = false) {
      const p = this.center(polygon);
      const sub = !preview && node.kind !== 'room' ? this.slotSummary(node) : '';
      return `<text data-plan-label="${esc(node.id)}" ${preview ? 'data-preview-label="true"' : ''} x="${p.x}" y="${sub ? p.y - 6 : p.y}" text-anchor="middle" dominant-baseline="central"
        fill="${preview ? '#ecfeff' : '#f8fafc'}" stroke="#0b1220" stroke-width="3" paint-order="stroke" stroke-linejoin="round"
        font-size="${node.kind === 'room' ? 17 : 13}" pointer-events="none">${esc(node.name)}</text>${sub ? `<text x="${p.x}" y="${p.y + 9}" text-anchor="middle" dominant-baseline="central" fill="#94a3b8" stroke="#0b1220" stroke-width="2" paint-order="stroke" font-size="10" pointer-events="none">${esc(sub)}</text>` : ''}`;
    },
    drawPlan() {
      if (!this.plan) return '';
      const outline = this.points(this.plan.outline);
      const view = regionsOf(this.plan);
      const hosts = new Set(view.walls.map(wall => wall.host));
      const preview = this.snap;
      const previewPolygon = preview ? preview.split[preview.wall.side] : this.mode === 'place' && this.placementPreview;
      const previewNode = previewPolygon && this.placementNodes.find(node => node.id === this.selected);
      const roomLabels = [], itemLabels = [];
      const shapes = this.placementNodes.map(node => {
        const room = node.kind === 'room';
        const polygon = room ? view.regions[node.id === this.plan.remainder_room ? 'outline' : node.id] : this.plan.shapes[node.id];
        if (!polygon || previewNode?.id === node.id) return '';
        const raw = this.plan.shapes[node.id];
        const shared = room && (!raw || hosts.has(node.id));
        const fill = room ? (node.id === this.selected ? '#28536a' : '#243d5b') : '#364923';
        (room ? roomLabels : itemLabels).push(this.planLabel(node, polygon));
        return `${shared && raw ? `<polygon points="${this.points(raw)}" fill="none" stroke="#7dd3fc" stroke-width="2" pointer-events="none"/>` : ''}
          <polygon data-node="${esc(node.id)}" points="${this.points(polygon)}" fill="${fill}" stroke="${shared ? 'none' : this.selected === node.id ? '#fbbf24' : room ? '#7dd3fc' : '#bef264'}" stroke-width="2" cursor="${shared ? 'pointer' : 'move'}"/>`;
      }).join('');
      const walls = view.walls.map(wall => {
        const [a, b] = wall.hits;
        const coords = `x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}"`;
        return `<line data-shared-wall="${esc(wall.room_id)}" ${coords} stroke="${this.selected === wall.room_id ? '#fbbf24' : '#a5f3fc'}" stroke-width="4" pointer-events="none"/>
          <line data-node="${esc(wall.room_id)}" data-part="wall" ${coords} stroke="transparent" stroke-width="18" cursor="${wall.axis === 'x' ? 'ew-resize' : 'ns-resize'}"/>`;
      }).join('');
      const hintedShape = previewNode ? `<polygon data-placement-preview="${esc(previewNode.id)}" points="${this.points(previewPolygon)}" fill="#0e7490" fill-opacity=".46" stroke="#a5f3fc" stroke-width="2" stroke-dasharray="6 4" pointer-events="none"/>` : '';
      const hintedWall = preview ? `<line data-partition-preview="true" x1="${preview.split.hits[0].x}" y1="${preview.split.hits[0].y}" x2="${preview.split.hits[1].x}" y2="${preview.split.hits[1].y}" stroke="#67e8f9" stroke-width="4" stroke-dasharray="10 6" pointer-events="none"/>
        <circle cx="${preview.corner.x}" cy="${preview.corner.y}" r="8" fill="#fbbf24" pointer-events="none"/>` : '';
      const polygon = this.selectedOutline;
      const handles = polygon.map((a, i) => {
        const b = polygon[(i+1)%polygon.length];
        return `<line x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke="${i === this.selectedEdge ? '#fbbf24' : '#67e8f9'}" stroke-width="3" pointer-events="none"/>
          <line data-node="${esc(this.selected)}" data-part="edge" data-index="${i}" x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke="transparent" stroke-width="18" cursor="move"/>`;
      }).join('') + polygon.map((p, i) => `<circle data-node="${esc(this.selected)}" data-part="vertex" data-index="${i}" cx="${p.x}" cy="${p.y}" r="7" fill="${(this.plan.free_corners[this.selected] || []).includes(i) ? '#f0abfc' : '#e0f2fe'}" stroke="${i === this.selectedCorner ? '#fbbf24' : '#155e75'}" stroke-width="2" cursor="move"/>`).join('');
      const door = this.placedDoor;
      return `<defs><pattern id="floor-plan-grid" width="25" height="25" patternUnits="userSpaceOnUse"><path d="M25 0H0V25" fill="none" stroke="#263148" stroke-width="1"/></pattern></defs>
        <rect width="1000" height="680" fill="url(#floor-plan-grid)"/>
        <polygon data-node="outline" points="${outline}" fill="#182637" stroke="#64748b" stroke-width="3"/>
        ${shapes}${walls}${handles}${hintedShape}${hintedWall}${itemLabels.join('')}${roomLabels.join('')}${previewNode ? this.planLabel(previewNode, previewPolygon, true) : ''}${door ? this.doorSymbol(door) : ''}${this.doorPreview ? this.doorSymbol(this.doorPreview, true) : ''}`;
    },
    planPointerDown(event) {
      if (this.deletingRoom) return;
      if (this.mode) return this.placeOnCanvas(event);
      const {node, part, index} = event.target.dataset;
      if (node) this.beginPlanDrag(event, node, part, Number(index) || 0);
    },
    nudgePlan(event) {
      const steps = {ArrowLeft: [-1,0], ArrowRight: [1,0], ArrowUp: [0,-1], ArrowDown: [0,1]};
      const step = steps[event.key], points = this.selectedOutline;
      if (!step || this.mode || this.savingPlan || this.deletingRoom) return;
      const wall = this.plan.partitions.find(wall => wall.room_id === this.selected);
      if (!points.length && !wall) return;
      event.preventDefault();
      const [dx,dy] = step.map(delta => delta*(event.shiftKey ? 10 : 1));
      if (wall) return this.movePartition(wall.room_id, wall.at + (wall.axis === 'x' ? dx : dy));
      const part = this.selectedCorner !== null ? 'vertex' : this.selectedEdge !== null ? 'edge' : 'body';
      this.movePlanPolygon(copy(points), part, this.selectedCorner ?? this.selectedEdge ?? 0, dx, dy);
    },
    placeOnCanvas(event) {
      if (!this.mode || this.savingPlan || event.button !== 0) return;
      const p = this.canvasPoint(event);
      if (this.mode === 'door') {
        const door = this.doorAt(p);
        if (!door) return;
        this.plan.entrance = door;
        this.doorPreview = null;
        this.planDirty = true;
        this.mode = '';
        return;
      }
      const polygon = this.placementBox(p);
      if (this.selected.startsWith('area:') && this.commitPartition(this.cornerSnap(polygon))) return;
      this.plan.shapes[this.selected] = polygon;
      this.planDirty = true;
      this.mode = '';
    },
    placementBox(p) {
      const room = this.selected.startsWith('area:');
      const w = room ? 160 : 46, h = room ? 120 : 32;
      return rectangle(clamp(p.x-w/2, 0, 1000-w), clamp(p.y-h/2, 0, 680-h), w, h);
    },
    cornerSnap(box, dx = 0, dy = 0) {
      const center = this.center(box), view = regionsOf(this.plan);
      let best = null;
      for (const [host, polygon] of Object.entries(view.regions)) {
        if (host === this.selected) continue;
        if (this.plan.partitions.some(wall => wall.host === this.selected)) continue;
        const hostCenter = this.center(polygon);
        const size = Math.abs(polygon.reduce((sum, p, i) => {
          const next = polygon[(i+1) % polygon.length];
          return sum + p.x*next.y - p.y*next.x;
        }, 0));
        for (const corner of polygon) {
          const distance = Math.min(...box.map(p => Math.hypot(p.x-corner.x, p.y-corner.y)));
          if (distance > 48 || (best && (best.distance < distance || (best.distance === distance && best.size <= size)))) continue;
          const axis = (dx || dy ? Math.abs(dx) >= Math.abs(dy) : Math.abs(center.x-corner.x) >= Math.abs(center.y-corner.y)) ? 'x' : 'y';
          const side = corner[axis] < hostCenter[axis] ? 'low' : 'high';
          const values = box.map(point => point[axis]);
          const thickness = Math.max(...values) - Math.min(...values);
          const at = Math.round(corner[axis] + (side === 'low' ? thickness : -thickness));
          const split = cut(polygon, axis, at);
          if (split) best = {corner, distance, size, split, wall: {host, axis, side, at, room_id: this.selected}};
        }
      }
      return best;
    },
    commitPartition(preview) {
      if (!preview) return false;
      const candidate = {...this.plan, shapes: {...this.plan.shapes}, partitions: [...this.plan.partitions, preview.wall]};
      delete candidate.shapes[this.selected];
      if (!regionsOf(candidate).valid) return false;
      this.plan.shapes = candidate.shapes;
      this.plan.partitions = candidate.partitions;
      delete this.plan.free_corners[this.selected];
      this.mode = '';
      this.snap = null;
      this.planDirty = true;
      return true;
    },
    useRemainder() {
      if (!this.canUseRemainder) return;
      this.plan.remainder_room = this.selected;
      this.mode = '';
      this.snap = null;
      this.planDirty = true;
    },
    doorAt(p) {
      const outline = this.plan.outline;
      let nearest = 28**2, door = null;
      outline.forEach((a, edge) => {
        const b = outline[(edge+1) % outline.length], dx = b.x-a.x, dy = b.y-a.y;
        const length = Math.hypot(dx, dy);
        if (length < doorWidth) return;
        const offset = clamp(((p.x-a.x)*dx+(p.y-a.y)*dy)/(length*length), 0, 1);
        const distance = (p.x-a.x-dx*offset)**2 + (p.y-a.y-dy*offset)**2;
        if (distance < nearest) {
          nearest = distance;
          const margin = doorWidth/(2*length);
          door = {edge, offset: clamp(offset, margin, 1-margin)};
        }
      });
      return door;
    },
    beginPlanDrag(event, id, part = 'body', index = 0) {
      if (this.mode || this.savingPlan || event.button !== 0) return;
      event.stopPropagation();
      event.preventDefault();
      this.$refs.planCanvas.focus({preventScroll: true});
      this.selectPlacement(id);
      const start = this.canvasPoint(event);
      if (part === 'wall') {
        const wall = this.plan.partitions.find(wall => wall.room_id === id);
        this.drag = {pointer: event.pointerId, part, id, axis: wall.axis, at: wall.at, start: start[wall.axis]};
        this.$refs.planCanvas.setPointerCapture(event.pointerId);
        return;
      }
      const polygon = copy(this.selectedOutline);
      if (!polygon.length) return;
      if (part === 'edge') this.selectedEdge = index;
      if (part === 'vertex') this.selectedCorner = index;
      this.drag = {pointer: event.pointerId, x: start.x, y: start.y, polygon, part, index};
      this.$refs.planCanvas.setPointerCapture(event.pointerId);
    },
    updatePlanDrag(event) {
      if (this.mode === 'door') { this.doorPreview = this.doorAt(this.canvasPoint(event)); return; }
      if (this.mode === 'place') {
        this.placementPreview = this.placementBox(this.canvasPoint(event));
        this.snap = this.selected.startsWith('area:') ? this.cornerSnap(this.placementPreview) : null;
        return;
      }
      if (!this.drag || event.pointerId !== this.drag.pointer) return;
      const p = this.canvasPoint(event);
      if (this.drag.part === 'wall') {
        const {id, axis, at, start} = this.drag;
        return this.movePartition(id, at + Math.round(p[axis]-start));
      }
      const {x, y, polygon, part, index} = this.drag;
      const dx = Math.round(p.x-x), dy = Math.round(p.y-y);
      this.movePlanPolygon(polygon, part, index, dx, dy);
      if (part === 'body' && this.selected.startsWith('area:') && Math.hypot(dx, dy) > 3) {
        this.snap = this.cornerSnap(this.selectedOutline, dx, dy);
      }
    },
    finishPlanDrag() {
      if (this.drag?.part === 'body' && this.snap) this.commitPartition(this.snap);
      this.cancelPlanDrag();
    },
    cancelPlanDrag() {
      this.drag = null;
      this.snap = null;
      this.placementPreview = null;
    },
    movePartition(id, at) {
      const partitions = this.plan.partitions.map(wall => wall.room_id === id ? {...wall, at} : wall);
      if (!regionsOf({...this.plan, partitions}).valid) return;
      if (partitions.every((wall, i) => wall.at === this.plan.partitions[i].at)) return;
      this.plan.partitions = partitions;
      this.planDirty = true;
    },
    canEditOutline(polygon) {
      const candidate = this.selected === 'outline' ? {...this.plan, outline: polygon}
        : {...this.plan, shapes: {...this.plan.shapes, [this.selected]: polygon}};
      return regionsOf(candidate).valid;
    },
    movePlanPolygon(polygon, part, index, dx, dy) {
      const n = polygon.length;
      const next = (index+1)%n;
      const from = part === 'body' ? polygon.map((_, i) => i) : part === 'edge' ? [index, next] : [index];
      const free = new Set(this.plan.free_corners[this.selected] || []);
      const axis = part === 'edge' && lockedAxis(polygon[index], polygon[next]);
      if (axis === 'x') dy = 0;
      if (axis === 'y') dx = 0;
      const result = copy(polygon);
      // Move each connected run as a unit so locked walls keep their horizontal or vertical axis.
      for (const [coordinate, amount, limit] of [['x', dx, 1000], ['y', dy, 680]]) {
        const queue = [...from], moving = new Set(queue);
        for (const i of queue) {
          if (free.has(i)) continue;
          for (const j of [(i+n-1)%n, (i+1)%n]) {
            if (!moving.has(j) && !free.has(j) && lockedAxis(polygon[i], polygon[j]) === coordinate) {
              queue.push(j);
              moving.add(j);
            }
          }
        }
        const coords = queue.map(i => polygon[i][coordinate]);
        const delta = clamp(amount, -Math.min(...coords), limit-Math.max(...coords));
        for (const i of queue) result[i][coordinate] += delta;
      }
      const current = this.selectedOutline;
      if (new Set(result.map(p => `${p.x},${p.y}`)).size < n || result.every((p, i) => p.x === current[i].x && p.y === current[i].y)) return;
      if (this.plan.partitions.length && !this.canEditOutline(result)) return;
      for (let i = 0; i < n; i++) current[i] = result[i];
      this.planDirty = true;
    },
    toggleFreeCorner() {
      const i = this.selectedCorner, polygon = this.selectedOutline;
      if (i === null || this.savingPlan) return;
      const flags = this.plan.free_corners[this.selected] || [];
      if (flags.includes(i)) {
        const a = polygon[(i+polygon.length-1)%polygon.length], b = polygon[(i+1)%polygon.length], p = polygon[i];
        if (!lockedAxis(a, p) || !lockedAxis(p, b)) {
          const candidates = [{x:a.x, y:b.y}, {x:b.x, y:a.y}].filter(c => !polygon.some(q => q.x === c.x && q.y === c.y));
          if (!candidates.length) { this.error = 'Align this corner with its adjoining walls before locking it.'; return; }
          const point = candidates.sort((a,b) => Math.hypot(a.x-p.x,a.y-p.y)-Math.hypot(b.x-p.x,b.y-p.y))[0];
          const result = polygon.map((p, j) => j === i ? point : p);
          if (!this.canEditOutline(result)) { this.error = 'That corner would break a shared wall.'; return; }
          polygon[i] = point;
        }
        this.plan.free_corners[this.selected] = flags.filter(n => n !== i);
      } else {
        this.plan.free_corners[this.selected] = [...flags, i];
      }
      this.error = '';
      this.planDirty = true;
    },
    splitPlanEdge() {
      const i = this.selectedEdge, polygon = this.selectedOutline;
      if (i === null || polygon.length >= 32) return;
      const a = polygon[i], b = polygon[(i+1)%polygon.length];
      polygon.splice(i+1, 0, {x: (a.x+b.x)/2, y: (a.y+b.y)/2});
      this.plan.free_corners[this.selected] = (this.plan.free_corners[this.selected] || []).map(n => n > i ? n+1 : n);
      const door = this.selected === 'outline' && this.plan.entrance;
      if (door && door.edge > i) door.edge++;
      else if (door && door.edge === i) {
        if (door.offset > .5) { door.edge++; door.offset = 2*door.offset-1; }
        else door.offset *= 2;
      }
      this.planDirty = true;
    },
    async addPlanNode() {
      const name = this.draftName.trim();
      if (!name || this.creating || (this.draftKind !== 'room' && !this.draftRoom)) return;
      this.creating = true;
      this.error = '';
      const id = name.toLowerCase().replace(/[^a-z0-9]+/g, '-') + '-' + Math.random().toString(36).slice(2, 6);
      try {
        if (this.draftKind === 'room') {
          await this.saveRoom(id, {name, floor_id: this.storey});
          this.draftRoom = id;
          this.selectPlacement(`area:${id}`);
        } else {
          this.house = await this.fetchJson('/api/house/shell', {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({id, name, area_id: this.draftRoom, kind: this.draftKind}),
          });
          this.selectPlacement(id);
        }
        this.draftName = '';
      } catch (err) { this.error = err.message; }
      finally { this.creating = false; }
    },
    async addPlanStorey() {
      if (this.planDirty || this.creating || this.savingPlan || !this.storeyName.trim() || this.storeyLevel === '') return;
      this.creating = true;
      this.error = '';
      try {
        const res = await this.fetchJson('/api/house/floors', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({name: this.storeyName.trim(), level: Number(this.storeyLevel)}),
        });
        this.house = res.house;
        this.openPlan(res.floor_id);
        this.storeyName = this.storeyLevel = '';
        this.showStoreyForm = false;
      } catch (err) { this.error = err.message; }
      finally { this.creating = false; }
    },
    async savePlan() {
      if (this.savingPlan) return;
      if (!regionsOf(this.plan).valid) { this.error = 'A shared wall no longer divides its host outline.'; return; }
      this.savingPlan = true;
      this.error = '';
      try {
        this.house = await this.fetchJson(`/api/house/floors/${encodeURIComponent(this.storey)}/plan`, {
          method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(this.plan),
        });
        this.planDirty = false;
        this.steps = (await this.fetchJson('/api/progress')).steps || [];
      } catch (err) { this.error = err.message; }
      finally { this.savingPlan = false; }
    },
  };
}
