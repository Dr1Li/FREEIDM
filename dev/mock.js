/* Dev harness: fakes the Python bridge so the UI can be rendered and
   inspected in a plain browser. Not shipped with the app. */
const SAMPLE = [
  { id:'a1', url:'https://youtube.com/watch?v=1', kind:'media', title:'Big Buck Bunny 60fps 4K - Official Blender Foundation Short Film',
    thumbnail:'https://i.ytimg.com/vi/aqz-KE-bpKQ/mqdefault.jpg', site:'Youtube', filename:'',
    format_id:'bv*', format_label:'2160p60', audio_only:false, status:'downloading',
    total:678800000, downloaded:201400000, speed:11800000, eta:41, error:'', percent:29.7, connections:8 },
  { id:'a2', url:'https://example.com/ubuntu-24.04.iso', kind:'direct', title:'ubuntu-24.04.2-desktop-amd64.iso',
    thumbnail:null, site:'', filename:'ubuntu-24.04.2-desktop-amd64.iso', format_id:null, format_label:'',
    audio_only:false, status:'downloading', total:6203234304, downloaded:4408234304, speed:28400000,
    eta:63, error:'', percent:71.1, connections:8 },
  { id:'a3', url:'https://youtube.com/watch?v=3', kind:'media', title:'Creative Commons Mix — Episode 14',
    thumbnail:null, site:'Youtube', filename:'', format_id:'ba/b', format_label:'Audio only',
    audio_only:true, status:'merging', total:9800000, downloaded:9800000, speed:0, eta:null,
    error:'', percent:100, connections:1 },
  { id:'a4', url:'https://youtube.com/watch?v=4', kind:'media', title:'Blender Open Movie — Spring (2019)',
    thumbnail:null, site:'Youtube', filename:'', format_id:'bv*', format_label:'1080p60',
    audio_only:false, status:'paused', total:412000000, downloaded:88300000, speed:0, eta:null,
    error:'', percent:21.4, connections:8 },
  { id:'a5', url:'https://queued.example/file.zip', kind:'direct', title:'project-assets-2026.zip',
    thumbnail:null, site:'', filename:'project-assets-2026.zip', format_id:null, format_label:'',
    audio_only:false, status:'queued', total:184300000, downloaded:0, speed:0, eta:null,
    error:'', percent:0, connections:8 },
  { id:'a6', url:'https://broken.example/x', kind:'direct', title:'project-archive-2026.7z',
    thumbnail:null, site:'', filename:'project-archive-2026.7z', format_id:null, format_label:'',
    audio_only:false, status:'failed', total:null, downloaded:0, speed:0, eta:null,
    error:'Server refused the file request: HTTP 403 Forbidden', percent:0, connections:8 },
  { id:'a7', url:'https://youtube.com/watch?v=7', kind:'media', title:'Sintel (2010) — Durian Open Movie Project',
    thumbnail:null, site:'Youtube', filename:'Sintel.mkv', format_id:'bv*', format_label:'1440p60',
    audio_only:false, status:'done', total:1340000000, downloaded:1340000000, speed:0, eta:null,
    error:'', percent:100, connections:8 },
];

const SETTINGS = {
  download_dir:'C:\\Users\\you\\Downloads\\FREEIDM', categorize:true,
  filename_template:'%(title)s [%(id)s].%(ext)s', max_concurrent:3, connections:8,
  retries:10, default_quality:'1080', audio_format:'mp3', sponsorblock:true,
  subtitles:true, subtitle_langs:'en', embed_metadata:true, embed_chapters:true,
  clipboard_watch:true, cookies_browser:'', proxy:'', speed_limit_kb:0,
  close_to_tray:true, notify_on_complete:true,
};

const MOCK_FORMATS = [
  {id:'f144',label:'144p',ext:'mp4',kind:'video',height:144,fps:30,vcodec:'av01',acodec:'mp4a',filesize:14800000,estimated:false,note:'video+audio merge'},
  {id:'f240',label:'240p',ext:'mp4',kind:'video',height:240,fps:30,vcodec:'av01',acodec:'mp4a',filesize:17800000,estimated:false,note:'video+audio merge'},
  {id:'f360',label:'360p',ext:'mp4',kind:'video',height:360,fps:30,vcodec:'av01',acodec:'mp4a',filesize:25700000,estimated:false,note:'video+audio merge'},
  {id:'f480',label:'480p',ext:'mp4',kind:'video',height:480,fps:30,vcodec:'av01',acodec:'mp4a',filesize:36700000,estimated:false,note:'video+audio merge'},
  {id:'f720',label:'720p60',ext:'mp4',kind:'video',height:720,fps:60,vcodec:'av01',acodec:'mp4a',filesize:79900000,estimated:false,note:'video+audio merge'},
  {id:'f1080',label:'1080p60',ext:'mp4',kind:'video',height:1080,fps:60,vcodec:'av01',acodec:'mp4a',filesize:146200000,estimated:false,note:'video+audio merge'},
  {id:'f1440',label:'1440p60',ext:'mkv',kind:'video',height:1440,fps:60,vcodec:'av01',acodec:'mp4a',filesize:336400000,estimated:true,note:'video+audio merge'},
  {id:'f2160',label:'2160p60',ext:'mkv',kind:'video',height:2160,fps:60,vcodec:'av01',acodec:'mp4a',filesize:711700000,estimated:true,note:'video+audio merge'},
  {id:'fa',label:'Audio',ext:'mp3',kind:'audio',height:null,fps:null,vcodec:null,acodec:'mp4a',abr:129,filesize:10300000,estimated:false,note:'best audio stream'},
];

const items = SAMPLE.slice();
window.pywebview = { api: {
  get_state: async () => {
    const active = items.filter(i => ['downloading','merging','probing'].includes(i.status));
    return { items, clipboard: window.__mockClip ?? 'https://www.youtube.com/watch?v=aqz-KE-bpKQ',
      stats:{ active:active.length, queued:items.filter(i=>i.status==='queued').length,
        done:items.filter(i=>i.status==='done').length,
        failed:items.filter(i=>i.status==='failed').length,
        speed:active.reduce((s,i)=>s+(i.speed||0),0), limit_kb:0 } };
  },
  get_settings: async () => SETTINGS,
  save_settings: async () => true,
  probe: async () => ({ kind:'media', url:'x', title:'Big Buck Bunny 60fps 4K - Official Blender Foundation Short Film',
    thumbnail:'https://i.ytimg.com/vi/aqz-KE-bpKQ/mqdefault.jpg', site:'Youtube', duration:635, formats:MOCK_FORMATS }),
  quick_add: async () => ({kind:'media', id:'new'}),
  add: async () => ({id:'new'}), add_many: async () => ({added:3, failed:0}),
  pause: async(id)=>{ const i=items.find(x=>x.id===id); if(i){i.status='paused';i.speed=0;} return true; },
  resume: async(id)=>{ const i=items.find(x=>x.id===id); if(i){i.status='queued';} return true; },
  retry: async()=>true,
  remove: async(id, del)=>{ const k=items.findIndex(x=>x.id===id); if(k>=0) items.splice(k,1);
    window.__lastRemove={id, del:!!del}; return true; },
  clear_finished: async()=>true, set_speed_limit: async()=>true, set_default_quality: async()=>true,
  dismiss_clipboard: async()=>{ window.__mockClip = null; return true; },
  choose_folder: async()=>'C:\\Users\\you\\Videos', open_folder: async()=>true,
  open_file: async()=>true,
  copy_link: async()=>true,
  retry_all: async()=>{ let n=0; items.forEach(i=>{ if(i.status==='failed'){i.status='queued';i.error='';n++;} }); return n; },
  update_ytdlp: async()=>'yt-dlp is up to date (2026.10.26)',
}};
window.addEventListener('DOMContentLoaded', () =>
  setTimeout(() => window.dispatchEvent(new Event('pywebviewready')), 0));
