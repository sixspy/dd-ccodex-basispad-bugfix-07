window.SleevesView = {
  props: ["rows"],
  emits: ["refresh"],
  data() {
    return { detail: {} };
  },
  async mounted() {
    await this.loadDetails();
  },
  watch: {
    rows: { deep: true, handler() { this.loadDetails(); } }
  },
  methods: {
    async loadDetails() {
      const out = {};
      for (const s of this.rows || []) {
        try { out[s.id] = await BasisAPI.sleeve(s.id); } catch (e) { out[s.id] = null; }
      }
      this.detail = out;
    }
  },
  template: `
  <div class="panel">
    <h3>策略纸面簿</h3>
    <table>
      <thead><tr><th>编码</th><th>名称</th><th>负责人</th><th>权益</th><th>敞口上限</th><th>可撮合委托</th><th>已撤销(禁撮)</th><th>状态</th></tr></thead>
      <tbody>
        <tr v-for="r in rows" :key="r.id">
          <td>{{ r.code }}</td><td>{{ r.title }}</td><td>{{ r.owner }}</td>
          <td>{{ r.base_equity }}</td><td>{{ r.max_gross_exposure }}</td>
          <td>{{ detail[r.id] ? detail[r.id].openable_tickets : '-' }}</td>
          <td><span class="tag" :class="detail[r.id] && detail[r.id].cancelled_tickets ? 'bad' : ''">{{ detail[r.id] ? detail[r.id].cancelled_tickets : '-' }}</span></td>
          <td><span class="tag" :class="r.status==='active'?'ok':(r.status==='frozen'?'warn':'')">{{ r.status }}</span></td>
        </tr>
      </tbody>
    </table>
  </div>`
};
