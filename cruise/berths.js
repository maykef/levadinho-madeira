// Berth bookings page (apram.pt/reserva-cais) with its date filter set: node berths.js <url> <from> <until> <out.html>
// The page is a Livewire form; the unfiltered page shows only the next ~2 months.
const puppeteer = require('puppeteer-core');
(async () => {
  const [url, from, until] = process.argv.slice(2);
  const b = await puppeteer.launch({executablePath: '/usr/bin/google-chrome', headless: true, args: ['--no-sandbox']});
  const p = await b.newPage();
  await p.goto(url, {waitUntil: 'networkidle2', timeout: 60000});
  // open filters if hidden
  
  for (const [m, v] of [['arrival_from', from], ['arrival_until', until]]) {
    await p.evaluate((m, v) => { const e = [...document.querySelectorAll('input')].find(x => [...x.attributes].some(a => a.name.startsWith('wire:model') && a.value === m)); e.value = v; e.dispatchEvent(new Event('input', {bubbles:true})); e.dispatchEvent(new Event('change', {bubbles:true})); }, m, v);
  }
  await new Promise(r=>setTimeout(r,800));
  await p.evaluate(() => { const e = document.querySelector('[wire\\:click="filterData"]'); e && e.click(); });
  await new Promise(r=>setTimeout(r,5000));
  const html = await p.content();
  require('fs').writeFileSync(process.argv[5] || '/dev/stdout', html);
  await b.close();
})();
