/* FreshTrack — Main JS v3 */

// ─── Sidebar ───
const sidebar  = document.getElementById('sidebar');
const overlay  = document.getElementById('sidebarOverlay');
const openBtn  = document.getElementById('sidebarOpen');
const closeBtn = document.getElementById('sidebarClose');

function openSidebar()  {
  sidebar?.classList.add('open');
  overlay?.classList.add('open');
  document.body.style.overflow = 'hidden';
}
function closeSidebar() {
  sidebar?.classList.remove('open');
  overlay?.classList.remove('open');
  document.body.style.overflow = '';
}

openBtn?.addEventListener('click', openSidebar);
closeBtn?.addEventListener('click', closeSidebar);
overlay?.addEventListener('click', closeSidebar);

window.addEventListener('resize', () => {
  if (window.innerWidth >= 1025) closeSidebar();
});

// ─── Auto-dismiss alerts ───
setTimeout(() => {
  document.querySelectorAll('#global-flash .alert').forEach(el => {
    try { bootstrap.Alert.getOrCreateInstance(el).close(); } catch(e) {}
  });
}, 5000);

// ─── Notification badge live update ───
async function refreshBadge() {
  try {
    const r    = await fetch('/notifications/unread_count');
    const data = await r.json();
    document.querySelectorAll('.notif-badge, .nav-badge').forEach(el => {
      el.textContent = data.count;
      el.style.display = data.count > 0 ? 'flex' : 'none';
    });
  } catch(e) {}
}
if (document.querySelector('.notif-badge, .nav-badge')) {
  setInterval(refreshBadge, 60000);
}
