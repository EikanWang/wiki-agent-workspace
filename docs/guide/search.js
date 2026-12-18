const input = document.querySelector('input');
const statusLine = document.querySelector('[role=status]');
input.parentElement.hidden = false;
function filterTopics() {
  const query = input.value.trim().toLowerCase();
  let count = 0;
  for (const section of document.querySelectorAll('section')) {
    const heading = section.querySelector('h2').textContent;
    let found = false;
    for (const item of section.querySelectorAll('[data-labels]')) {
      const summary = item.tagName === 'H2' ? section.querySelector('p').textContent : '';
      const match = `${heading} ${item.textContent} ${summary} ${item.dataset.labels}`.toLowerCase().includes(query);
      if (match) count++;
      if (item.tagName === 'LI') item.hidden = !match;
      found ||= match;
    }
    section.hidden = !found;
  }
  const noun = count === 1 ? 'guide' : 'guides';
  statusLine.textContent = count ? `${count} ${query ? 'matching ' : ''}${noun}` : 'No matches. Try a shorter name.';
}
input.addEventListener('input', filterTopics);
window.addEventListener('pageshow', filterTopics);
