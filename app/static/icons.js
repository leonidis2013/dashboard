// Simple line icons (24x24, stroke). Pick by name in the portal; unknown names show the first letter.
const ICONS = {
  home: '<path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/><path d="M10 20v-6h4v6"/>',
  printer: '<rect x="4" y="3" width="16" height="18" rx="1"/><path d="M4 8h16"/><path d="M12 8v5"/><path d="M10 13h4l-2 3z"/><path d="M8 19h8"/>',
  house: '<path d="M4 20V10l8-6 8 6v10z"/><circle cx="12" cy="13" r="2.5"/>',
  camera: '<rect x="3" y="7" width="18" height="13" rx="2"/><circle cx="12" cy="13.5" r="3.5"/><path d="M8 7l1.5-3h5L16 7"/>',
  gauge: '<path d="M4 17a8 8 0 1 1 16 0"/><path d="M12 17l4-6"/><circle cx="12" cy="17" r="1"/>',
  grid: '<rect x="4" y="4" width="7" height="7"/><rect x="13" y="4" width="7" height="7"/><rect x="4" y="13" width="7" height="7"/><rect x="13" y="13" width="7" height="7"/>',
  chart: '<path d="M4 20V4"/><path d="M4 20h16"/><path d="M7 16l4-5 3 3 5-7"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3c3 3 3 15 0 18c-3-3-3-15 0-18z"/>',
  server: '<rect x="4" y="4" width="16" height="7" rx="1"/><rect x="4" y="13" width="16" height="7" rx="1"/><path d="M8 7.5h.01M8 16.5h.01"/>',
  network: '<rect x="9" y="3" width="6" height="5"/><rect x="3" y="16" width="6" height="5"/><rect x="15" y="16" width="6" height="5"/><path d="M12 8v4M6 16v-4h12v4"/>',
  music: '<path d="M9 18V5l11-2v13"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/>',
  disc: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2.5"/><path d="M12 6a6 6 0 0 1 6 6"/>',
  light: '<path d="M9 18h6M10 21h4"/><path d="M12 3a6 6 0 0 0-4 10.5c.7.7 1 1.5 1 2.5h6c0-1 .3-1.8 1-2.5A6 6 0 0 0 12 3z"/>',
  thermometer: '<path d="M10 4a2 2 0 0 1 4 0v10a4 4 0 1 1-4 0z"/><path d="M12 9v7"/>',
  cube: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M12 12l8-4.5M12 12L4 7.5M12 12v9"/>',
  notebook: '<rect x="5" y="3" width="14" height="18" rx="1"/><path d="M9 3v18M12 8h4M12 12h4"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1"/>',
  power: '<path d="M12 3v9"/><path d="M6.3 6.3a8 8 0 1 0 11.4 0"/>',
  stop: '<path d="M8 3h8l5 5v8l-5 5H8l-5-5V8z"/><path d="M12 8v5M12 16h.01"/>',
  pause: '<path d="M9 5v14M15 5v14"/>',
  play: '<path d="M7 4l13 8-13 8z"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
};

function icon(name, label) {
  const body = ICONS[name];
  if (!body) {
    const ch = (label || name || '?').trim().charAt(0).toUpperCase();
    return `<svg viewBox="0 0 24 24" class="icon"><text x="12" y="17" text-anchor="middle" font-size="14" fill="currentColor" stroke="none" font-weight="700">${ch}</text></svg>`;
  }
  return `<svg viewBox="0 0 24 24" class="icon" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;
}

// Weather icons (colored, 48x48) keyed by Home Assistant condition names.
const WX_CLOUD = '<path d="M14 36h21a8 8 0 0 0 0-16 11 11 0 0 0-21.2 3A6.6 6.6 0 0 0 14 36z" fill="#9aa7b6"/>';
const WX_SUN = (cx, cy, r) => `<g stroke="#f5b83d" stroke-width="2.6" stroke-linecap="round">${[0, 45, 90, 135, 180, 225, 270, 315]
  .map((a) => { const t = a * Math.PI / 180; return `<line x1="${cx + Math.cos(t) * (r + 4)}" y1="${cy + Math.sin(t) * (r + 4)}" x2="${cx + Math.cos(t) * (r + 8)}" y2="${cy + Math.sin(t) * (r + 8)}"/>`; }).join('')}</g><circle cx="${cx}" cy="${cy}" r="${r}" fill="#f5b83d"/>`;
const WX_DROPS = (n) => Array.from({ length: n }, (_, i) => `<line x1="${17 + i * 7}" y1="39" x2="${14 + i * 7}" y2="45" stroke="#4fa3ff" stroke-width="2.6" stroke-linecap="round"/>`).join('');
const WX = {
  'sunny': WX_SUN(24, 24, 9),
  'clear-night': '<path d="M30 8a15 15 0 1 0 10 26A13 13 0 0 1 30 8z" fill="#c9d4f2"/>',
  'partlycloudy': WX_SUN(17, 17, 7) + WX_CLOUD,
  'cloudy': WX_CLOUD,
  'fog': WX_CLOUD + '<g stroke="#9aa7b6" stroke-width="2.6" stroke-linecap="round"><line x1="10" y1="41" x2="38" y2="41"/><line x1="14" y1="46" x2="34" y2="46"/></g>',
  'rainy': WX_CLOUD + WX_DROPS(3),
  'pouring': WX_CLOUD + WX_DROPS(4),
  'snowy': WX_CLOUD + '<g fill="#e8f1ff"><circle cx="17" cy="42" r="2.3"/><circle cx="25" cy="45" r="2.3"/><circle cx="33" cy="42" r="2.3"/></g>',
  'snowy-rainy': WX_CLOUD + WX_DROPS(2) + '<circle cx="33" cy="43" r="2.3" fill="#e8f1ff"/>',
  'hail': WX_CLOUD + '<g fill="#d7e6ff"><circle cx="18" cy="42" r="2.6"/><circle cx="30" cy="44" r="2.6"/></g>',
  'lightning': WX_CLOUD + '<path d="M25 30l-6 9h5l-3 8 9-11h-5l3-6z" fill="#f5d33d"/>',
  'lightning-rainy': WX_CLOUD + WX_DROPS(2) + '<path d="M29 30l-5 8h4l-2 7 8-10h-5l3-5z" fill="#f5d33d"/>',
  'windy': '<g stroke="#9aa7b6" stroke-width="2.8" stroke-linecap="round" fill="none"><path d="M6 18h24a5 5 0 1 0-5-5"/><path d="M6 26h32a5 5 0 1 1-5 5"/><path d="M6 34h18"/></g>',
};
WX['windy-variant'] = WX.windy;
WX['exceptional'] = '<circle cx="24" cy="24" r="16" fill="none" stroke="#f85149" stroke-width="3"/><path d="M24 15v11M24 31v2" stroke="#f85149" stroke-width="3.2" stroke-linecap="round"/>';
const WX_NAMES = { 'sunny': 'Sunny', 'clear-night': 'Clear', 'partlycloudy': 'Partly cloudy', 'cloudy': 'Cloudy', 'fog': 'Fog',
  'rainy': 'Rain', 'pouring': 'Heavy rain', 'snowy': 'Snow', 'snowy-rainy': 'Sleet', 'hail': 'Hail', 'lightning': 'Lightning',
  'lightning-rainy': 'Thunderstorms', 'windy': 'Windy', 'windy-variant': 'Windy', 'exceptional': 'Severe weather' };
function wxIcon(cond, cls) {
  return `<svg viewBox="0 0 48 48" class="${cls || 'wx'}">${WX[cond] || WX.cloudy}</svg>`;
}
