// Christmas theme: a string of lights under the title, snow, a star trail, and a
// food truck that drives a tree along a small street as the page scrolls,
// switching on the street lights and house windows as it passes.
//
// index.html loads this file (and xmas.css) only while the theme is on. It adds
// its own elements and never touches the schedule, so if it fails the list still
// works.
(() => {
    const root = document.documentElement;
    const box = document.querySelector('.container');
    const header = document.querySelector('.header');
    const still = matchMedia('(prefers-reduced-motion: reduce)').matches;

    const BULBS = ['#e5483d', '#f2b63c', '#37a86b', '#4b92e0'];
    const GOLD = ['#ffd66b', '#fff3c9', '#ffb84a'];
    const SNOW = '#eaf2f2';
    const WIRE = '#0a2028';
    const TRUCK = { width: 178, height: 120, rear: 36, front: 144, wheel: 11.5 };

    let W = 0;
    let H = 0;
    let truck = null;
    let lamps = [];
    let flakes = [];
    let sparks = [];

    const rand = (a, b) => a + Math.random() * (b - a);
    const n1 = (n) => +n.toFixed(1);

    const make = (tag, className) => {
        const el = document.createElement(tag);
        el.className = className;
        el.setAttribute('aria-hidden', 'true');
        return el;
    };

    // ---------- drawing ----------

    // About three bulbs in five twinkle, at three different paces.
    const twinkle = (k) => ['xmas-twinkle', 'xmas-twinkle b', 'xmas-twinkle c', '', ''][(k * 7) % 5];

    const bulb = (x, y, r, k, halo = 2.4) => {
        const at = `cx="${n1(x)}" cy="${n1(y)}" fill="${BULBS[k % 4]}"`;
        return `<g class="${twinkle(k)}"><circle ${at} r="${n1(r * halo)}" opacity=".24"/><circle ${at} r="${r}"/></g>`;
    };

    // Anything the truck switches on as it passes x.
    const lamp = (x, svg) => `<g class="xmas-lamp" data-x="${n1(x)}">${svg}</g>`;

    // One sagging length of wire with `count` bulbs.
    function wire(x1, x2, y, { sag, count, r, color, width = 1.3, first = 0, wrap = (x, svg) => svg }) {
        let svg = `<path d="M${n1(x1)} ${y}Q${n1((x1 + x2) / 2)} ${y + 2 * sag} ${n1(x2)} ${y}" fill="none" stroke="${color}" stroke-width="${width}"/>`;
        for (let i = 0; i < count; i++) {
            const t = (i + .5) / count;
            const x = x1 + (x2 - x1) * t;
            svg += wrap(x, bulb(x, y + 4 * sag * t * (1 - t) + r * .9, r, first + i));
        }
        return svg;
    }

    function titleLights(small) {
        const w = header.clientWidth;
        const r = small ? 2.4 : 2.8;
        const sag = small ? 6 : 9;
        const spans = Math.max(2, Math.round(w / (small ? 166 : 246)));
        const span = w / spans;
        const count = Math.max(4, Math.round(span / (r * 13.5)));
        let svg = '';
        for (let i = 0; i < spans; i++) {
            svg += wire(i * span, (i + 1) * span, 3, { sag, count, r, color: '#5d8791', first: i * count });
        }
        for (let i = 0; i <= spans; i++) svg += `<circle cx="${n1(i * span)}" cy="3" r="2.2" fill="#a9c6cb"/>`;
        return `<svg width="${w}" height="${sag * 2 + 22}">${svg}</svg>`;
    }

    const starPath = (x, y, r) => {
        let d = '';
        for (let i = 0; i < 8; i++) {
            const q = i % 2 ? r * .36 : r;
            const a = i * Math.PI / 4;
            d += `${i ? 'L' : 'M'}${n1(x + q * Math.sin(a))} ${n1(y - q * Math.cos(a))}`;
        }
        return `${d}Z`;
    };

    // A spruce in curved tiers, standing up: light on the right, shade on the left.
    function spruce(w, h, tiers, dark, light) {
        const cx = w / 2;
        const base = h * .91;
        let svg = `<rect x="${cx - w * .055}" y="${base - 4}" width="${w * .11}" height="${h - base + 4}" fill="#6b4a38"/>`;
        for (let i = tiers - 1; i >= 0; i--) {
            const top = base * i / (tiers + .9);
            const bottom = base * (i + 1.9) / (tiers + .9);
            const half = w / 2 * (i + 1.25) / (tiers + .25);
            const tall = bottom - top;
            const dip = h * .03;
            const side = (m) => `C${n1(cx + m * half * .12)} ${n1(top + tall * .45)} ${n1(cx + m * half * .55)} ${n1(bottom - tall * .2)} ${n1(cx + m * half)} ${n1(bottom)}Q${n1(cx + m * half * .5)} ${n1(bottom + dip)} ${cx} ${n1(bottom + dip * .7)}`;
            svg += `<path d="M${cx - .6} ${n1(top)}${side(1)}L${cx - .6} ${n1(bottom)}Z" fill="${light}"/><path d="M${cx} ${n1(top)}${side(-1)}Z" fill="${dark}"/>`;
        }
        return svg;
    }

    function truckArt(scale) {
        const wheel = (cx) => `<g class="xmas-wheel" data-cx="${cx}"><circle cx="${cx}" cy="108" r="11.5" fill="#14252b"/><circle cx="${cx}" cy="108" r="5" fill="#c9d6d6"/><path d="M${cx} 103.5v9M${cx - 4.5} 108h9" stroke="#14252b" stroke-width="1.5"/></g>`;
        const treeLights = [[-3, 34], [6, 52], [-8, 63], [3, 78], [14, 90], [-14, 93], [0, 104]]
            .map(([x, y], k) => bulb(26 + x, y, 2.7, k + 1, 2)).join('');
        const awning = [0, 1, 2, 3, 4, 5, 6]
            .map((k) => `<path d="M${n1(20 + k * 11.14)} 53h11.14v9a5.57 5.57 0 0 1-11.14 0Z" fill="${k % 2 ? '#f6efe0' : '#1d5a45'}"/>`).join('');
        const wreath = [...Array(10)]
            .map((_, k) => `<circle cx="${n1(147 + 5.2 * Math.cos(k * .628))}" cy="${n1(89 + 5.2 * Math.sin(k * .628))}" r="2" fill="${k % 2 ? '#2f8663' : '#1d5a45'}"/>`).join('');
        return `<svg class="xmas-truck" width="${TRUCK.width * scale}" height="${TRUCK.height * scale}" viewBox="0 0 ${TRUCK.width} ${TRUCK.height}">
            <defs><linearGradient id="xmas-beam"><stop stop-color="#ffe9a8" stop-opacity=".7"/><stop offset="1" stop-color="#ffe9a8" stop-opacity="0"/></linearGradient></defs>
            <path d="M167 88L246 72V119H167Z" fill="url(#xmas-beam)"/>
            <g transform="translate(130 20) rotate(-101) translate(-26 -132)">${spruce(52, 142, 4, '#57b58c', '#2f8663')}${treeLights}<path d="${starPath(26, -5, 10.5)}" fill="#ffd66b"/></g>
            <path d="M60 46C56 38 56 32 61 26M104 46C99 34 99 18 105 7" fill="none" stroke="#f6efe0" stroke-width="2.2" stroke-linecap="round"/>
            <path d="M8 51a6 6 0 0 1 6-6H122a6 6 0 0 1 6 6V104H8Z" fill="#d9402f"/><path d="M8 51a6 6 0 0 1 6-6H122a6 6 0 0 1 6 6v1H8Z" fill="#f07a66"/>
            <path d="M127 58H146Q152 58 155 64L162 80Q169 82 169 88V104H127Z" fill="#d9402f"/>
            <path d="M8 93H169V104H8Z" fill="#a92c20"/><path d="M127 58V104" stroke="#a92c20" stroke-width="1.2"/>
            <path d="M134 64H145Q148 64 150 68L155 79H134Z" fill="#bfe3ea"/><path d="M134 64h7l-7 12Z" fill="#fff" opacity=".6"/>
            ${wreath}<path d="M147 94l-3.5 4.5h2.5l1 1.5 1-1.5h2.5Z" fill="#ffd66b"/>
            <rect x="24" y="62" width="70" height="24" fill="#ffe2a0"/><path d="M44 86V76a7 7 0 0 1 14 0v10Z" fill="#1d5a45"/><circle cx="51" cy="70" r="4.8" fill="#d79b74"/><path d="M46 68.5h10q.5-6.5-5-6.5t-5 6.5Z" fill="#fff"/><path d="M70 86v-8h5v8ZM78 86v-6h5v6Z" fill="#d9402f"/>
            <rect x="20" y="85" width="78" height="4" rx="1" fill="#f6efe0"/>${awning}
            <rect x="164" y="85" width="5" height="7" rx="2" fill="#fff3c4"/><rect x="7" y="86" width="4" height="7" rx="1.5" fill="#ffb3a6"/><rect x="163" y="98" width="9" height="5" rx="2" fill="#c9d6d6"/>
            ${wheel(TRUCK.rear)}${wheel(TRUCK.front)}
        </svg>`;
    }

    // Rooftops: sawtooth brewery, gable, flat roof, fermenter tanks, gable, repeat.
    function town(h, s) {
        const WALLS = ['#153e4a', '#17434f', '#133a45'];
        const base = h - 12;
        const y = (v) => n1(base - v * s);
        let svg = '';
        for (let i = 0, left = -30 * s; left < W + 40; i++) {
            const x = (v) => n1(left + v * s);
            const wall = WALLS[i % 3];
            const roof = (d) => `<path d="${d}" fill="none" stroke="#7fa3aa" stroke-width="${3 * s}" stroke-linejoin="round" stroke-linecap="round"/>`;
            let width;
            let windows = [];
            switch (i % 5) {
                case 0:
                    width = 138;
                    svg += `<path d="M${x(0)} ${base}V${y(80)}L${x(40)} ${y(102)}V${y(80)}L${x(80)} ${y(102)}V${y(80)}L${x(120)} ${y(102)}H${x(138)}V${base}Z" fill="${wall}"/>`
                        + roof(`M${x(0)} ${y(80)}L${x(39)} ${y(102)}M${x(41)} ${y(80)}L${x(79)} ${y(102)}M${x(81)} ${y(80)}L${x(119)} ${y(102)}H${x(138)}`);
                    windows = [[14, 66], [36, 66], [58, 66], [80, 66]];
                    break;
                case 2:
                    width = 96;
                    svg += `<path d="M${x(0)} ${base}V${y(90)}H${x(96)}V${base}Z" fill="${wall}"/>` + roof(`M${x(-1)} ${y(90)}H${x(97)}`);
                    windows = [[12, 76], [34, 76], [56, 76], [77, 76]];
                    break;
                case 3:
                    width = 84;
                    svg += [0, 29, 58].map((a, k) => {
                        const dome = `M${x(a)} ${y(82)}a${13 * s} ${11 * s} 0 0 1 ${26 * s} 0`;
                        return `<path d="${dome}V${base}H${x(a)}Z" fill="${WALLS[(k + 1) % 3]}"/><path d="${dome}q${-6.5 * s} ${5 * s} ${-13 * s} ${4 * s}t${-13 * s} ${-4 * s}Z" fill="#7fa3aa"/>`;
                    }).join('');
                    break;
                default:
                    width = 72;
                    svg += `<path d="M${x(50)} ${y(84)}V${y(108)}h${9 * s}V${y(78)}ZM${x(3)} ${base}V${y(72)}L${x(36)} ${y(102)}L${x(69)} ${y(72)}V${base}Z" fill="${wall}"/>`
                        + roof(`M${x(-1)} ${y(69)}L${x(36)} ${y(103)}L${x(73)} ${y(69)}`);
                    windows = [[19, 64], [43, 64]];
            }
            svg += windows.map(([a, b], k) => {
                const pane = `x="${x(a)}" y="${y(b)}" width="${n1(10 * s)}" height="${n1(13 * s)}"`;
                return `<rect ${pane} fill="#0f323c"/>` + lamp(x(a), `<rect ${pane} fill="#ffd98a" opacity="${(i + k) % 4 === 0 ? .45 : 1}"/>`);
            }).join('');
            left += (width + 20) * s;
        }
        return svg;
    }

    function street(h, ground, { gap, up, sag, r, post }) {
        const top = h - up;
        const count = 6;
        let posts = '';
        let caps = '';
        for (let i = 0, x = gap * -.65; x < W + gap; i++, x += gap) {
            posts += `<path d="M${n1(x)} ${n1(ground(x) + 4)}V${top}" stroke="${WIRE}" stroke-width="${post}"/>`
                + wire(x, x + gap, top + 3, { sag, count, r, color: WIRE, first: i * (count + 1), wrap: lamp });
            caps += `<ellipse cx="${n1(x)}" cy="${top}" rx="${n1(post * 1.3)}" ry="${n1(post * .8)}" fill="${SNOW}"/>`;
        }
        return posts + caps;
    }

    function snowbank(h, ground, depth) {
        let front = `M0 ${h}`;
        let shade = front;
        for (let x = 0; x <= W + 12; x += 12) {
            front += `L${x} ${n1(ground(x))}`;
            shade += `L${x} ${n1(ground(x) + depth + 4 * Math.sin(x / 60))}`;
        }
        return `<path d="${front}V${h}Z" fill="${SNOW}"/><path d="${shade}V${h}Z" fill="#cfe0e3"/>`;
    }

    // ---------- elements ----------

    const snow = make('canvas', 'xmas-layer xmas-snow');
    const trail = make('canvas', 'xmas-layer xmas-trail');
    const scene = make('div', 'xmas-scene');
    const lights = make('div', 'xmas-title-lights');
    const snowCtx = snow.getContext('2d');
    const trailCtx = trail.getContext('2d');
    document.body.prepend(snow);
    document.body.append(scene, trail);
    header.append(lights);

    function build() {
        W = root.clientWidth;
        H = innerHeight;
        const small = W < 700;
        const h = small ? 92 : 132;
        const scale = small ? .46 : .6;
        const ground = (x) => h - (small ? 18 : 26) + (small ? 2.5 : 5) * Math.sin(x / (small ? 110 : 260) + .6);
        const layer = (svg) => `<svg width="${W}" height="${h}">${svg}</svg>`;
        const poles = small
            ? { gap: 104, up: 72, sag: 6.5, r: 1.9, post: 1.6 }
            : { gap: 180, up: 104, sag: 12, r: 2.7, post: 2.2 };

        const ratio = Math.min(2, devicePixelRatio || 1);
        for (const ctx of [snowCtx, trailCtx]) {
            ctx.canvas.width = W * ratio;
            ctx.canvas.height = H * ratio;
            ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
        }

        root.style.setProperty('--scene', `${h}px`);
        root.classList.add('xmas-ready');
        lights.innerHTML = titleLights(small);
        scene.innerHTML = layer(town(h, small ? .36 : .52) + street(h, ground, poles))
            + truckArt(scale)
            + layer(snowbank(h, ground, small ? 8 : 11));

        lamps = [...scene.querySelectorAll('.xmas-lamp')].map((el) => ({ el, x: +el.dataset.x, on: false }));
        const width = TRUCK.width * scale;
        truck = {
            el: scene.querySelector('.xmas-truck'),
            wheels: [...scene.querySelectorAll('.xmas-wheel')],
            scale,
            width,
            ground,
            from: W * .05,
            to: W * .98 - width,
            // Drives in from off screen the first time, then keeps its place.
            x: truck ? truck.x : -width * 1.1,
            drawn: false,
        };

        flakes = Array.from({ length: Math.min(150, Math.round(W * H / 8500)) }, () => (
            { x: rand(0, W), y: rand(0, H), size: rand(.35, 1), phase: rand(0, 6.3) }
        ));
        if (still) driveTruck(1);
        if (snowing) drawSnow(0, 0);
    }

    // ---------- motion ----------

    // Scroll position sets where the truck is headed; `ease` is how much of the
    // remaining way it covers this frame.
    function driveTruck(ease) {
        const max = root.scrollHeight - innerHeight;
        const progress = max > 0 ? Math.min(1, Math.max(0, scrollY / max)) : 0;
        const goal = truck.from + progress * (truck.to - truck.from);
        const step = (goal - truck.x) * ease;
        if (truck.drawn && Math.abs(step) < .02) return;
        truck.drawn = true;
        truck.x += step;

        const { scale, x } = truck;
        const rear = x + TRUCK.rear * scale;
        const front = x + TRUCK.front * scale;
        const yRear = truck.ground(rear);
        const yFront = truck.ground(front);
        const y = (yRear + yFront) / 2 - TRUCK.height * scale + 2 * scale;
        const tilt = Math.atan2(yFront - yRear, front - rear) * 180 / Math.PI;
        truck.el.style.transform = `translate(${x.toFixed(1)}px,${y.toFixed(1)}px) rotate(${tilt.toFixed(2)}deg)`;
        const spin = (x / scale / TRUCK.wheel * 180 / Math.PI).toFixed(0);
        for (const w of truck.wheels) w.setAttribute('transform', `rotate(${spin} ${w.dataset.cx} 108)`);

        const nose = x + truck.width * .9;
        const arrived = x > truck.to - 10 * scale;
        for (const l of lamps) {
            const on = arrived || nose > l.x;
            if (on !== l.on) {
                l.on = on;
                l.el.classList.toggle('on', on);
            }
        }
    }

    function drawSnow(t, dt) {
        const { left, right } = box.getBoundingClientRect();
        snowCtx.clearRect(0, 0, W, H);
        snowCtx.fillStyle = '#fff';
        for (const f of flakes) {
            f.y += (16 + 34 * f.size) * dt;
            f.x += (Math.sin(t / 1400 + f.phase) * 9 - 16) * f.size * dt;
            if (f.y > H + 5) { f.y = -5; f.x = rand(0, W * 1.1); }
            if (f.x < -6) f.x = W + 5;
            // Fainter behind the list so it never competes with the text.
            snowCtx.globalAlpha = (f.x > left && f.x < right ? .26 : .9) * (.45 + .55 * f.size);
            snowCtx.beginPath();
            snowCtx.arc(f.x, f.y, 2.5 * f.size + .3, 0, 7);
            snowCtx.fill();
        }
    }

    function spark(x, y, spread) {
        sparks.push({
            x, y, vx: rand(-1, 1) * spread, vy: rand(-.8, .8) * spread + 8,
            age: 0, life: rand(.6, 1.25), size: rand(2.2, 6.5), turn: rand(0, 1.5),
            color: GOLD[Math.floor(rand(0, GOLD.length))],
        });
    }

    let trailClear = true;
    function drawTrail(dt) {
        if (!sparks.length && trailClear) return;
        trailClear = !sparks.length;
        trailCtx.clearRect(0, 0, W, H);
        sparks = sparks.filter((p) => (p.age += dt) < p.life);
        for (const p of sparks) {
            p.vy += 46 * dt;
            p.x += p.vx * dt;
            p.y += p.vy * dt;
            const left = 1 - p.age / p.life;
            trailCtx.globalAlpha = left;
            trailCtx.fillStyle = p.color;
            trailCtx.beginPath();
            for (let i = 0; i < 8; i++) {
                const r = p.size * left * (i % 2 ? .3 : 1);
                const a = i * Math.PI / 4 + p.turn;
                trailCtx.lineTo(p.x + r * Math.sin(a), p.y - r * Math.cos(a));
            }
            trailCtx.fill();
        }
    }

    // ---------- pointer ----------

    let from = null;
    addEventListener('pointermove', (e) => {
        if (still || !snowing || e.pointerType === 'touch') return;
        const to = { x: e.clientX, y: e.clientY };
        from = from || to;
        const dist = Math.hypot(to.x - from.x, to.y - from.y);
        if (dist < 7) return;
        const count = Math.min(14, Math.floor(dist / 7));
        for (let i = 0; i < count; i++) {
            spark(from.x + (to.x - from.x) * i / count, from.y + (to.y - from.y) * i / count, 13);
        }
        from = to;
    }, { passive: true });
    root.addEventListener('pointerleave', () => { from = null; });
    // Touch screens have no cursor, so a tap throws a few sparks instead.
    addEventListener('pointerdown', (e) => {
        if (still || !snowing || e.pointerType !== 'touch') return;
        for (let i = 0; i < 12; i++) spark(e.clientX, e.clientY, 70);
    }, { passive: true });

    // ---------- snow on/off, remembered for this visitor ----------

    const KEY = 'xmas-snow-off';
    let snowing = true;
    try { snowing = localStorage.getItem(KEY) !== '1'; } catch (e) { /* storage blocked */ }
    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'xmas-toggle';
    const label = () => { toggle.textContent = snowing ? 'Turn off the snow' : 'Turn on the snow'; };
    label();
    toggle.addEventListener('click', () => {
        snowing = !snowing;
        label();
        sparks = [];
        snowCtx.clearRect(0, 0, W, H);
        trailCtx.clearRect(0, 0, W, H);
        if (snowing) drawSnow(0, 0);
        try { localStorage.setItem(KEY, snowing ? '0' : '1'); } catch (e) { /* storage blocked */ }
    });
    [...document.querySelectorAll('.author-info')].pop().append(toggle);

    // ---------- start ----------

    build();

    // Rebuild when the width changes. Height alone changes constantly on phones as
    // the address bar slides away, so only react to a big change there.
    let timer;
    const resized = () => {
        clearTimeout(timer);
        timer = setTimeout(() => {
            if (root.clientWidth !== W || Math.abs(innerHeight - H) > 120) build();
        }, 100);
    };
    addEventListener('resize', resized);
    // Also fires when the list loads and a scrollbar narrows the page.
    new ResizeObserver(resized).observe(root);

    if (still) {
        addEventListener('scroll', () => driveTruck(1), { passive: true });
    } else {
        let last = performance.now();
        const frame = (t) => {
            const dt = Math.min(.05, Math.max(0, (t - last) / 1000));
            last = t;
            if (snowing) {
                drawSnow(t, dt);
                drawTrail(dt);
            }
            driveTruck(.07);
            requestAnimationFrame(frame);
        };
        requestAnimationFrame(frame);
    }

    // A tab left open past the end date goes back to the normal page by itself.
    if (window.xmasEnds) {
        const expire = () => { if (Date.now() >= window.xmasEnds) location.reload(); };
        document.addEventListener('visibilitychange', expire);
        setInterval(expire, 60000);
    }
})();
