export const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
export const timeOf = d => (d instanceof Date ? d : new Date(d)).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'});
export const shortTitle = t => String(t || '').replace(/#Shorts/gi, '').trim();
