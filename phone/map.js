(() => {
  const $ = id => document.getElementById(id);
  const cities = ['Bengaluru', 'Hyderabad', 'Remote'];
  const center = [[12.9716,77.5946],[17.385,78.4867]];
  // Approximate neighbourhood centres, never office addresses.
  const areas = [
    [
      ['Thirumenahalli',13.086,77.641,/thirumenahalli|tirumenahalli/i],
      ['HSR Layout',12.911,77.645,/\bhsr\b/i],
      ['Koramangala',12.935,77.624], ['Whitefield',12.969,77.75],
      ['Bellandur',12.93,77.678], ['Indiranagar',12.978,77.64],
      ['Electronic City',12.845,77.66,/electroni(?:c|cs) city/i],
      ['Marathahalli',12.959,77.697], ['Manyata Tech Park',13.048,77.621,/manyata/i],
      ['BTM Layout',12.916,77.61,/\bBTM\b/i], ['Bannerghatta Road',12.9,77.6],
      ['Brookefield',12.966,77.718], ['Kadubeesanahalli',12.939,77.696],
      ['Kalyan Nagar',13.023,77.643], ['MG Road',12.974,77.61,/m\.?\s*g\.? road/i],
      ['KR Puram',13.007,77.695,/k\.?\s*r\.? puram/i], ['Rajajinagar',12.991,77.553],
      ['Malleshwaram',13.003,77.57,/malleshwaram|malleswaram/i], ['Bagmane Tech Park',12.979,77.663],
      ['Basavanagudi',12.941,77.575], ['Banaswadi',13.012,77.652],
      ['Devanahalli',13.248,77.712], ['Hoodi',12.991,77.715], ['Varthur',12.94,77.746],
      ['Sarjapur',12.861,77.786,/sarjapur(?! road| rd)/i], ['Kengeri',12.916,77.482],
      ['Jayanagar',12.93,77.583], ['Hebbal',13.035,77.597],
      ['Yelahanka',13.1,77.596], ['Domlur',12.961,77.638],
      ['JP Nagar',12.907,77.585,/j\.?\s*p\.? nagar/i],
      ['Mahadevapura',12.991,77.697], ['Sarjapur Road',12.916,77.68]
    ], [
      ['HITEC City',17.443,78.377,/hi[- ]?te(?:c|ch) city/i],
      ['Gachibowli',17.441,78.349], ['Madhapur',17.448,78.391],
      ['Kondapur',17.462,78.356], ['Financial District',17.417,78.341],
      ['Nanakramguda',17.421,78.346], ['Jubilee Hills',17.432,78.408],
      ['Banjara Hills',17.415,78.438], ['Kukatpally',17.485,78.413],
      ['Raidurg',17.426,78.377], ['Begumpet',17.444,78.469],
      ['Secunderabad',17.44,78.498], ['Manikonda',17.406,78.375]
    ]
  ];
  const jobs = [];
  for (const li of document.querySelectorAll('#listPane li[data-role]')) {
    const a = li.querySelector('a');
    jobs.push({...li.dataset, url:a.href, info:li.querySelector('p').textContent});
  }
  for (const tr of document.querySelectorAll('#listPane tbody tr')) {
    const a = tr.querySelector('th a');
    if (!a) continue;
    const c = Array.from(tr.cells, td => td.textContent);
    jobs.push({company:c[2], role:a.textContent, location:c[3], url:a.href,
      hint:a.querySelector('[data-area]')?.dataset.area || '', remote:/^Remote/i.test(c[6]), info:[c[3],c[4],c[5],c[6]].join(' · ')});
  }
  function categorize(jobs) {
    const buckets = [[],[],[]];
    for (const job of jobs) {
      const loc = job.location;
      const office = /hybrid|on.site|in.office/i.test(loc);
      const remote = job.remote || /remote/i.test(loc);
      let assigned = false;
      for (const [i, pattern] of [/\bbengaluru\b|\bbangalore\b/i,/\bhyderabad\b/i].entries()) {
        if (!pattern.test(loc)) continue;
        const place = job.hint && !(/bangalore|bengaluru/i.test(loc) && /hyderabad/i.test(loc))
          ? loc+' '+job.hint : loc;
        const known = areas[i].filter(([name,,,pattern]) =>
          pattern ? pattern.test(place) : place.toLowerCase().includes(name.toLowerCase()));
        buckets[i].push({...job, area: known.length===1 && (!remote || office) ? known[0] : null});
        assigned = true;
      }
      if (!assigned || remote) buckets[2].push(job);
    }
    return buckets;
  }
  const buckets = categorize(jobs);
  let city = 0, map, layer;
  try { city = Math.max(0, cities.indexOf(localStorage.getItem('jobsCity'))); } catch {}
  const remember = (key, val) => { try {localStorage.setItem(key,val);} catch {} };
  const node = (tag,text) => {
    const n = document.createElement(tag);
    n.textContent = text;
    return n;
  };
  function card(job) {
    const e = document.createElement('article');
    e.append(node('strong',job.company), node('h4',job.role), node('p',job.info));
    const a = node('a','Open application ↗');
    a.href = job.url;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    e.append(a);
    return e;
  }
  function init() {
    map = L.map('jobMap',{scrollWheelZoom:false,zoomControl:false,fadeAnimation:false,zoomAnimation:false});
    L.control.zoom({position:'topright'}).addTo(map);
    map.attributionControl.setPrefix(false);
    const tiles = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{
      maxZoom:19, attribution:'© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    }).addTo(map);
    tiles.on('tileerror', () => {
      if (city!==2) $('mapNote').textContent='Some map tiles couldn’t load. Browse the openings by area below.';
    });
    layer = L.layerGroup().addTo(map);
    map.on('moveend', () => {
      if (filtered && !$('areaSearch').disabled)
        $('areaStatus').textContent = 'Map moved. Tap Search this area to update the results.';
    });
  }
  let request = 0;
  let filtered = false;
  const cityOnly = node('button','');
  cityOnly.id='cityOnly';
  $('canvas').append(cityOnly);
  cityOnly.onclick=()=> $('cityRoles')?.scrollIntoView({block:'start'});
  function clearSearch() {
    request++;
    filtered = false;
    $('areaStatus').textContent = '';
    $('areaClear').hidden = true;
    $('areaSearch').disabled = false;
    $('areaSearch').textContent = 'Search this area';
    $('refresh').disabled = false;
  }
  function draw(selected = null) {
    if (!selected) clearSearch();
    const jobs = selected || buckets[city];
    const remote = city === 2;
    const groups = new Map();
    $('places').replaceChildren();
    $('canvas').hidden = remote || !window.L;
    $('areaTools').hidden = $('canvas').hidden;
    if (!remote && selected === null) {
      const jump=$('areaJump');
      jump.replaceChildren(new Option('Zoom to a neighbourhood…',''));
      for (const area of [...areas[city]].sort((a,b)=>a[0].localeCompare(b[0])))
        jump.add(new Option(area[0],String(areas[city].indexOf(area))));
    }
    Array.from($('cities').children).forEach((b,i) => b.setAttribute('aria-pressed',i===city));
    for (const job of jobs) {
      if (!groups.has(job.area)) groups.set(job.area,[]);
      groups.get(job.area).push(job);
    }
    const points = [...groups.keys()].filter(Boolean);
    const count = jobs.filter(j=>j.area).length;
    cityOnly.hidden = remote || !!selected || count === jobs.length;
    cityOnly.textContent = cities[city]+' · '+(jobs.length-count)+' without a pin ↓';
    $('mapNote').textContent = remote ? 'Remote options, including hybrid roles that offer remote work.' :
      !jobs.length ? 'No current openings in '+cities[city]+'.' :
      !window.L ? 'Map unavailable. Browse openings by area below.' :
      count + ' of ' + jobs.length + ' roles mapped · Pins show approximate areas, not office addresses.';
    if (!$('canvas').hidden) {
      if (!map) init();
      map.invalidateSize({pan:false});
      map.stop(); map.closePopup();
      layer.clearLayers();
      if (!selected) {
        if (points.length) map.fitBounds(points.map(p=>p.slice(1,3)),{padding:[48,60],maxZoom:13,animate:false});
        else map.setView(center[city],11,{animate:false});
      }
    }
    for (const area of [...groups.keys()].sort((a,b)=>Number(!!b)-Number(!!a))) {
      const roles = groups.get(area);
      const name = remote ? 'Remote options' : area ? area[0] : 'Area not specified';
      const group = document.createElement('section');
      if (!remote && !area) group.id='cityRoles';
      const heading = node('h3',name+' · '+roles.length);
      group.append(heading,...roles.map(card));
      $('places').append(group);
      if (!area || !map) continue;
      const firms = [...new Set(roles.map(r=>r.company))];
      const label = firms.join(', ')+' · '+name;
      const pin = L.marker(area.slice(1,3),{title:label,alt:label,icon:L.divIcon({
        className:'jobPin',html:String(roles.length),iconSize:[40,40],iconAnchor:[20,20]
      })}).addTo(layer);
      const popup = document.createElement('div');
      popup.append(node('strong',name));
      for (const role of roles) {
        const link = node('a',role.company+' · '+role.role+' ↗');
        link.href=role.url; link.target='_blank'; link.rel='noopener noreferrer';
        popup.append(link);
      }
      pin.bindPopup(popup,{maxWidth:220,maxHeight:150,offset:[0,-13]});
      if (points.length<=3) pin.bindTooltip(node('span',firms.length===1?firms[0]:name),
        {permanent:true,direction:'bottom',offset:[0,21]});
    }
  }
  cities.forEach((name,i)=>{
    const b=node('button',name+' '+buckets[i].length);
    b.onclick=()=>{city=i;remember('jobsCity',name);draw();};
    $('cities').append(b);
  });
  function show(on) {
    $('mapPane').hidden=!on;
    $('listPane').hidden=on;
    $('mapBtn').setAttribute('aria-pressed',on);
    $('listBtn').setAttribute('aria-pressed',!on);
    remember('jobsView',on?'map':'list');
    if (on) draw();
  }
  $('views').hidden=false;
  $('listBtn').onclick=()=>show(false);
  $('mapBtn').onclick=()=>show(true);
  $('areaJump').onchange=event=>{
    const key=event.target.value;
    if(key==='') return;
    map.stop(); map.closePopup();
    map.setView(areas[city][Number(key)].slice(1,3),14,{animate:false});
    event.target.value='';
  };
  $('resetMap').onclick=()=>draw();
  $('areaClear').onclick=()=>draw();
  $('areaSearch').onclick=async()=>{
    const token=++request;
    const search=$('areaSearch');
    const status=$('areaStatus');
    filtered=false;
    search.disabled=true;
    search.textContent='Searching…';
    $('areaClear').hidden=false;
    $('refresh').disabled=true;
    status.textContent='Checking job boards and application forms. You can keep moving the map.';
    try {
      let response=await fetch('area',{method:'POST',headers:{'X-Job-Search':'refresh'}});
      for(let i=0;token===request;i++){
        if(!response.ok || i>130) throw new Error();
        const data=await response.json();
        if(token!==request) return;
        if(data.status==='busy'){
          status.textContent='Job refresh in progress. Try again when it finishes.';
          return;
        }
        if(data.status==='done'){
          const bounds=map.getBounds();
          const visible=point=>bounds.contains(point.slice(1,3));
          const names=areas[city].filter(visible).map(a=>a[0]);
          const candidates=categorize(data.jobs)[city];
          const hits=candidates.filter(j=>j.area && visible(j.area));
          const unknown=candidates.filter(j=>!j.area).length;
          draw(hits);
          filtered=true;
          $('areaClear').hidden=false;
          const firms=new Set(hits.map(j=>j.company)).size;
          const stamp=new Date(data.time).toLocaleTimeString('en-IN',{hour:'2-digit',minute:'2-digit',timeZone:'Asia/Kolkata'});
          $('mapNote').textContent= !names.length ? 'No mapped neighbourhood centres here. Zoom out or move the map.' :
            (hits.length ? hits.length+' verified role'+(hits.length===1?'':'s')+' at '+firms+' '+(firms===1?'company':'companies') : 'No verified matches')+
            ' in '+(names.length<=3?names.join(', '):names.length+' visible neighbourhoods')+'.';
          status.textContent=data.reached+'/'+data.total+' boards · '+stamp+' IST · Approximate area centres'+
            (unknown?' · '+unknown+' without a mapped area excluded':'');
          return;
        }
        if(data.status!=='running') throw new Error();
        await new Promise(resolve=>setTimeout(resolve,2000));
        if(token!==request)return;
        response=await fetch('area',{cache:'no-store'});
      }
    } catch {
      if(token===request) status.textContent='Search failed. Previous results remain. Try again.';
    } finally {
      if(token===request){
        search.disabled=false;
        search.textContent='Search this area';
        $('refresh').disabled=false;
      }
    }
  };
  try {if(localStorage.getItem('jobsView')==='map') show(true);} catch {}
})();




