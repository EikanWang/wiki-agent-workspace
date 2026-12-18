const input = document.querySelector('input');
const statusLine = document.querySelector('[role=status]');
input.parentElement.hidden = false;
function filterTopics() {
  const query = input.value.trim().toLowerCase();
  let count = 0;
  for (const card of document.querySelectorAll('article')) {
    const heading = card.querySelector('h3');
    const matches = item => `${heading.textContent} ${item.dataset.labels} ${item.textContent}`.toLowerCase().includes(query);
    const main = matches(heading) || card.querySelector('p').textContent.toLowerCase().includes(query);
    let children = 0;
    for (const item of card.querySelectorAll('li')) {
      item.hidden = !matches(item);
      if (!item.hidden) children++;
    }
    const details = card.querySelector('details');
    if (details) {
      details.hidden = !children;
      details.open = Boolean(query && children);
      details.querySelector('summary').textContent = `Related guides (${children})`;
    }
    count += Number(main) + children;
    card.hidden = !main && !children;
  }
  for (const section of document.querySelectorAll('section')) {
    section.hidden = !section.querySelector('article:not([hidden])');
  }
  const noun = count === 1 ? 'guide' : 'guides';
  statusLine.textContent = count ? `${count} ${query ? 'matching ' : ''}${noun}` : 'No matches. Try a shorter name.';
}
input.addEventListener('input', filterTopics);
window.addEventListener('pageshow', filterTopics);
