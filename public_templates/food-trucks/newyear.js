// New Year theme: fireworks over the Seattle skyline, a countdown to midnight in
// Seattle, and a note from Steve. Scrolling sends the Space Needle's elevator up,
// and the Needle fires its own show when it reaches the top.
//
// index.html loads this file (and newyear.css) only while the theme is on. It adds
// its own elements and never touches the schedule, so if it fails the list still
// works.
(() => {
    const root = document.documentElement;
    const box = document.querySelector('.container');
    const header = document.querySelector('.header');
    const still = matchMedia('(prefers-reduced-motion: reduce)').matches;

    const MIDNIGHT = Date.parse('2027-01-01T00:00:00-08:00');
    // Counted from every version of data.json published for 2026, with spellings of
    // the same truck merged and entries such as "No Food Truck" left out.
    const NOTE = [
        '<strong>Note from Steve:</strong> Thanks for hanging out at Ballard breweries and food trucks in 2026! We listed over <strong>2,100 brewery visits</strong> by <strong>75 different food trucks</strong>.',
        'Most regular trucks: <span>🥇 Impeckable Chicken</span>, <span>🥈 Kaosamai Thai</span> and <span>🥉 Georgia’s Greek</span>. See you in line in 2027.',
    ];

    const GOLD = ['#ffd66b', '#fff3c9', '#ffb84a'];
    const COLORS = [['#ff5d5d', '#ffd98a'], ['#ffc857', '#fff3cf'], ['#6fb7ff', '#ffffff'], ['#7ce0b0', '#fff3cf'], ['#ff8fc7', '#ffffff'], ['#fff1d0', '#ff7a66']];
    const HILL = '#070c26';

    let W = 0;
    let H = 0;
    let small = false;
    let margin = 0; // empty width on each side of the list
    let clock = 0; // seconds of animation so far
    let needle = null;
    let fireworks = [];
    let sparks = [];
    let fade = null;

    const rand = (a, b) => a + Math.random() * (b - a);
    const pick = (list) => list[Math.floor(Math.random() * list.length)];
    const n1 = (n) => +n.toFixed(1);
    // The same "random" numbers every time, so the city never changes on a redraw.
    const sequence = (seed) => () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };

    const make = (tag, className) => {
        const el = document.createElement(tag);
        el.className = className;
        el.setAttribute('aria-hidden', 'true');
        return el;
    };

    // ---------- scenery ----------

    // The Space Needle, drawn at one unit per foot: 605 tall.
    const NEEDLE = { width: 160, height: 605, decks: [95, 240, 395] };
    function needleArt(height, left, top) {
        const part = (d, fill) => `<path d="${d}" fill="${fill}"/>`;
        const [white, shade] = ['#f4f6ff', '#b9c4ea'];
        let lattice = '';
        for (let y = 140; y < 590; y += 25) lattice += `M73 ${y}L87 ${y + 12.5}L73 ${y + 25}`;
        return `<svg class="ny-needle" width="${n1(height * NEEDLE.width / NEEDLE.height)}" height="${n1(height)}" viewBox="0 0 ${NEEDLE.width} ${NEEDLE.height}" style="left:${n1(left)}px;top:${n1(top)}px">`
            + part('M73 126H87V600H73Z', '#3c4c8e')
            + `<path d="${lattice}" fill="none" stroke="#5d6fb5" stroke-width="2"/>`
            + '<g class="ny-elevator"><rect x="69" width="22" height="19" rx="3" fill="#ffcf5c"/><rect x="73" y="5" width="14" height="8" fill="#8a5a12"/></g>'
            + part('M52 124C59 165 65 205 65 240C65 335 43 475 23 600H35C52 478 73 338 73 240C73 205 67 165 61 124Z', white)
            + part('M108 124C101 165 95 205 95 240C95 335 117 475 137 600H125C108 478 87 338 87 240C87 205 93 165 99 124Z', shade)
            + part('M63 236H97V244H63ZM51 392H109V397H51Z', white)
            + part('M30 498H130L120 511H40Z', white)
            + part('M14 590H146L154 605H6Z', shade)
            + part('M30 108H130C122 116 106 117 108 127H52C54 117 38 116 30 108Z', shade)
            + part('M24 98H136L130 108H30Z', '#ffd98a')
            + part('M32 85H128L134 91H26Z', white)
            + part('M42 86C58 82 67 74 70 63H90C93 74 102 82 118 86Z', '#dfe5fb')
            + part('M2 91Q80 82 158 91L152 98Q80 102 8 98Z', '#fff')
            + part('M68 63H92L88 55H72ZM75 55H85V46H75ZM77.5 46L79.3 0H80.7L82.5 46Z', white)
            + '<circle class="ny-twinkle" cx="80" cy="3" r="5" fill="#ff6a5c"/></svg>';
    }

    const TRUCK = { width: 178, height: 120 };
    function truckArt(scale, left, top) {
        const wheel = (cx) => `<circle cx="${cx}" cy="108" r="11.5" fill="#14252b"/><circle cx="${cx}" cy="108" r="5" fill="#c9d6d6"/><path d="M${cx} 103.5v9M${cx - 4.5} 108h9" stroke="#14252b" stroke-width="1.5"/>`;
        const awning = [0, 1, 2, 3, 4, 5, 6]
            .map((k) => `<path d="M${n1(20 + k * 11.14)} 53h11.14v9a5.57 5.57 0 0 1-11.14 0Z" fill="${k % 2 ? '#f6efe0' : '#1d5a45'}"/>`).join('');
        return `<svg width="${TRUCK.width * scale}" height="${TRUCK.height * scale}" viewBox="0 0 ${TRUCK.width} ${TRUCK.height}" style="left:${n1(left)}px;top:${n1(top)}px">
            <path d="M34 45V34M102 45V34" stroke="#c9d6d6" stroke-width="2.4"/><rect x="24" y="14" width="88" height="24" rx="3" fill="#1d2433" stroke="#ffd98a" stroke-width="1.6"/><text x="70" y="33" text-anchor="middle" font-family="'Space Mono', monospace" font-weight="700" font-size="20" letter-spacing="4" fill="#ffd98a">2027</text>
            <path d="M8 51a6 6 0 0 1 6-6H122a6 6 0 0 1 6 6V104H8Z" fill="#d9402f"/><path d="M8 51a6 6 0 0 1 6-6H122a6 6 0 0 1 6 6v1H8Z" fill="#f07a66"/>
            <path d="M127 58H146Q152 58 155 64L162 80Q169 82 169 88V104H127Z" fill="#d9402f"/>
            <path d="M8 93H169V104H8Z" fill="#a92c20"/><path d="M127 58V104" stroke="#a92c20" stroke-width="1.2"/>
            <path d="M134 64H145Q148 64 150 68L155 79H134Z" fill="#bfe3ea"/><path d="M134 64h7l-7 12Z" fill="#fff" opacity=".6"/>
            <rect x="24" y="62" width="70" height="24" fill="#ffe2a0"/><path d="M44 86V76a7 7 0 0 1 14 0v10Z" fill="#1d5a45"/><circle cx="51" cy="70" r="4.8" fill="#d79b74"/><path d="M46 68.5h10q.5-6.5-5-6.5t-5 6.5Z" fill="#fff"/><path d="M70 86v-8h5v8ZM78 86v-6h5v6Z" fill="#d9402f"/>
            <rect x="20" y="85" width="78" height="4" rx="1" fill="#f6efe0"/>${awning}
            <rect x="164" y="85" width="5" height="7" rx="2" fill="#fff3c4"/><rect x="7" y="86" width="4" height="7" rx="1.5" fill="#ffb3a6"/><rect x="163" y="98" width="9" height="5" rx="2" fill="#c9d6d6"/>
            ${wheel(36)}${wheel(144)}
        </svg>`;
    }

    // Mount Rainier. (0, 0) is the middle of its base; x and y run in widths and heights.
    function rainier(cx, base, width, height) {
        const at = (x, y) => `${n1(cx + x * width)} ${n1(base - y * height)}`;
        const peak = `${at(-.13, .84)}Q${at(-.08, .97)} ${at(-.02, 1)}Q${at(.05, 1)} ${at(.09, .88)}`;
        return `<path d="M${at(-.62, 0)}C${at(-.4, .16)} ${at(-.25, .5)} ${peak}C${at(.2, .56)} ${at(.4, .18)} ${at(.62, 0)}Z" fill="#40508f"/>`
            + `<path d="M${at(-.27, .5)}Q${at(-.18, .74)} ${peak}Q${at(.15, .7)} ${at(.24, .48)}L${at(.16, .58)}L${at(.11, .44)}L${at(.04, .62)}L${at(-.03, .4)}L${at(-.09, .6)}L${at(-.17, .43)}L${at(-.2, .56)}Z" fill="#7383bd"/>`;
    }

    function city(base, s) {
        const random = sequence(77);
        const [stepX, stepY, pane] = small ? [4.6, 6, 1.7] : [7, 9, 2.6];
        const windows = (x, y, w, h) => {
            let svg = '';
            for (let b = y + stepY * .8; b < y + h - 4; b += stepY) {
                for (let a = x + stepX * .6; a < x + w - pane; a += stepX) {
                    if (random() < .34) svg += `<rect x="${n1(a)}" y="${n1(b)}" width="${pane}" height="${n1(pane * 1.35)}" fill="${random() < .8 ? '#ffd98a' : '#cfe0ff'}" opacity="${n1(.45 + random() * .5)}"/>`;
                }
            }
            return svg;
        };

        let svg = '';
        for (let x = -10; x < W;) {
            const w = (16 + random() * 26) * s;
            const downtown = Math.exp(-(((x / W - .5) / .3) ** 2));
            const h = (18 + random() * 24 + downtown * 30) * s;
            svg += `<path d="M${n1(x)} ${base + 20}V${n1(base - h)}h${n1(w)}V${base + 20}Z" fill="${random() < .5 ? '#1a2760' : '#162153'}"/>${windows(x, base - h, w, h)}`;
            x += w + (random() < .35 ? 5 * s : 0);
        }

        // 1201 Third, Two Union Square, Columbia Center, Rainier Square, Smith Tower
        const left = W * (small ? .5 : .52);
        const x = (v) => n1(left + v * s);
        const y = (v) => n1(base - v * s);
        const tower = (d, fill, a, w, h) => `<path d="${d}" fill="${fill}"/>${windows(left + a * s, base - h * s, w * s, h * s)}`;
        return svg
            + tower(`M${x(-104)} ${base}V${y(76)}H${x(-100)}V${y(84)}H${x(-96)}Q${x(-88)} ${y(98)} ${x(-80)} ${y(84)}H${x(-76)}V${y(76)}H${x(-72)}V${base}Z`, '#131d4c', -104, 32, 76)
            + tower(`M${x(-58)} ${base}V${y(80)}Q${x(-44)} ${y(94)} ${x(-30)} ${y(80)}V${base}Z`, '#17235a', -58, 28, 78)
            + tower(`M${x(-14)} ${base}V${y(112)}L${x(-2)} ${y(116)}V${y(124)}L${x(12)} ${y(128)}V${y(104)}L${x(24)} ${y(100)}V${base}Z`, '#0f1842', -14, 36, 108)
            + tower(`M${x(38)} ${base}V${y(92)}H${x(50)}Q${x(54)} ${y(50)} ${x(68)} ${y(36)}V${base}Z`, '#17235a', 38, 13, 88)
            + tower(`M${x(82)} ${base}V${y(50)}H${x(98)}V${base}ZM${x(83)} ${y(50)}L${x(90)} ${y(72)}L${x(97)} ${y(50)}Z`, '#131d4c', 82, 16, 48)
            + `<circle class="ny-twinkle" cx="${x(90)}" cy="${y(73)}" r="${2 * s}" fill="#8fb8ff"/>`;
    }

    // People watching from the hill: some wave, some hold a sparkler.
    function person(x, y, s, pose) {
        const line = (d) => `<path d="${d}" stroke="${HILL}" stroke-width="${n1(2.4 * s)}" stroke-linecap="round"/>`;
        let arms = '';
        if (pose === 'wave') arms = line(`M${n1(x - s)} ${n1(y - 13 * s)}L${n1(x - 7 * s)} ${n1(y - 23 * s)}M${n1(x + s)} ${n1(y - 13 * s)}L${n1(x + 7 * s)} ${n1(y - 23 * s)}`);
        if (pose === 'sparkler') {
            const [cx, cy] = [x + 11 * s, y - 23.5 * s];
            const rays = [0, 1, 2, 3].map((k) => {
                const [dx, dy] = [4.5 * s * Math.cos(k * Math.PI / 4), 4.5 * s * Math.sin(k * Math.PI / 4)];
                return `M${n1(cx - dx)} ${n1(cy - dy)}L${n1(cx + dx)} ${n1(cy + dy)}`;
            }).join('');
            arms = line(`M${n1(x)} ${n1(y - 13 * s)}L${n1(x + 8 * s)} ${n1(y - 19 * s)}`)
                + `<path class="ny-twinkle" d="${rays}" stroke="#ffe09a" stroke-width="${n1(1.1 * s)}" stroke-linecap="round"/>`;
        }
        return `<circle cx="${n1(x)}" cy="${n1(y - 19.5 * s)}" r="${n1(3.3 * s)}" fill="${HILL}"/><path d="M${n1(x - 4 * s)} ${n1(y)}v${n1(-11 * s)}a${n1(4 * s)} ${n1(4.5 * s)} 0 0 1 ${n1(8 * s)} 0v${n1(11 * s)}Z" fill="${HILL}"/>${arms}`;
    }

    // ---------- fireworks ----------

    // Every spark's path is worked out from its age, so there is no per-spark state.
    const SHELLS = {
        peony: { count: 120, drag: 2.7, gravity: 34, life: 2.1, tail: .24, steps: 4, width: 2.2 },
        ring: { count: 36, drag: 2.7, gravity: 30, life: 1.9, tail: .12, steps: 2, width: 2.4 },
        willow: { count: 84, drag: 1.7, gravity: 58, life: 3.3, tail: .8, steps: 8, width: 1.9, crackle: true },
        palm: { count: 13, drag: 2, gravity: 60, life: 2.5, tail: .6, steps: 7, width: 3 },
        fan: { count: 7, drag: 1.5, gravity: 90, life: 1.6, tail: .42, steps: 6, width: 2.4 },
    };

    function directions(kind, count, aim) {
        const tilt = rand(-.6, .6);
        const squash = rand(.35, .95);
        return Array.from({ length: count }, (_, i) => {
            const turn = i / count * 6.283;
            if (kind === 'fan') {
                const a = aim + (i / (count - 1) - .5) * .9;
                return [Math.cos(a), Math.sin(a)];
            }
            if (kind === 'palm') {
                const a = turn + rand(-.15, .15);
                return [Math.cos(a), Math.sin(a)];
            }
            if (kind === 'ring') {
                const [x, y] = [Math.cos(turn), Math.sin(turn) * squash];
                return [x * Math.cos(tilt) - y * Math.sin(tilt), x * Math.sin(tilt) + y * Math.cos(tilt)];
            }
            // Spread over a sphere, seen flat.
            const a = rand(0, 6.283);
            const r = Math.sqrt(1 - rand(-1, 1) ** 2) * rand(.88, 1);
            return [r * Math.cos(a), r * Math.sin(a)];
        });
    }

    function burst(x, y, { kind, radius, color, tip = '#ffffff', core, aim }) {
        const shell = SHELLS[kind];
        const share = radius < 60 ? .6 : 1;
        const layers = [{ ways: directions(kind, kind === 'fan' ? shell.count : Math.round(shell.count * share), aim), radius, color, tip }];
        if (core) layers.push({ ways: directions('peony', Math.round(26 * share)), radius: radius * .42, color: core, tip: core });
        fireworks.push({ x, y, shell, layers, born: clock, life: shell.life, draw: drawBurst });
    }

    function drawBurst(b, age) {
        const { drag, gravity, life, tail, steps, width, crackle } = b.shell;
        const dying = life * .42;
        const fadeIn = Math.min(1, age / .09);
        const alpha = age < dying ? fadeIn : fadeIn * (1 - (age - dying) / (life - dying));
        const at = (t) => {
            const spread = 1 - Math.exp(-drag * t);
            return [spread, gravity * (t - spread / drag) / drag * 1.6];
        };
        for (const layer of b.layers) {
            for (let j = steps - 1; j >= 0; j--) {
                const [r1, fall1] = at(Math.max(0, age - j * tail / steps));
                const [r2, fall2] = at(Math.max(0, age - (j + 1) * tail / steps));
                sky.globalAlpha = Math.max(0, alpha * (1 - j / steps) ** 1.3);
                sky.strokeStyle = j ? layer.color : layer.tip;
                sky.lineWidth = width * (1 - .6 * j / steps);
                sky.beginPath();
                layer.ways.forEach(([dx, dy], i) => {
                    if (crackle && age > life / 2 && (i + Math.floor(age * 9)) % 3 === 0) return;
                    sky.moveTo(b.x + dx * r2 * layer.radius, b.y + fall2 + dy * r2 * layer.radius);
                    sky.lineTo(b.x + dx * r1 * layer.radius + .01, b.y + fall1 + dy * r1 * layer.radius);
                });
                sky.stroke();
            }
        }
    }

    function launch(x0, y0, x, y, shell) {
        fireworks.push({ x0, y0, x, y, born: clock, life: rand(.8, 1.1), draw: drawRocket, then: () => burst(x, y, shell) });
    }

    function drawRocket(r, age) {
        const at = (t) => {
            const u = Math.max(0, Math.min(1, t / r.life));
            return [r.x0 + (r.x - r.x0) * u, r.y0 + (r.y - r.y0) * (1 - (1 - u) ** 2)];
        };
        sky.strokeStyle = '#ffe3a6';
        for (let j = 0; j < 5; j++) {
            sky.globalAlpha = .85 * (1 - j / 5);
            sky.lineWidth = 2.2 - j * .3;
            sky.beginPath();
            sky.moveTo(...at(age - j * .045));
            sky.lineTo(...at(age - (j + 1) * .045));
            sky.stroke();
        }
    }

    function anyShell(radius) {
        const kind = pick(['peony', 'peony', 'willow', 'ring', 'palm']);
        if (kind === 'willow') return { kind, radius: radius * 1.15, color: '#f2b04a', tip: '#fff0c4' };
        if (kind === 'palm') return { kind, radius, color: '#ffb54d', tip: '#fff0c4' };
        const [color, core] = pick(COLORS);
        return { kind, radius, color, core: Math.random() < .55 ? core : null };
    }

    // The Needle's own show leaves from the tower itself, as the real one does.
    function needleShow() {
        const { x, top, foot } = needle;
        const y = top + pick(NEEDLE.decks) * foot;
        const fan = { kind: 'fan', radius: Math.max(46, 210 * foot), color: pick(COLORS)[0] };
        burst(x - 8 * foot, y, { ...fan, aim: Math.PI + .5 });
        burst(x + 8 * foot, y, { ...fan, aim: -.5 });
        launch(x, top + 40 * foot, x + rand(-96, 96) * foot, Math.max(small ? H * .45 : 90, top - rand(20, 90) * foot - 20), anyShell(Math.max(50, 170 * foot)));
    }

    // Mostly beside the list; on a phone there is only the sky behind it.
    function skyShow() {
        let [x, y] = [rand(W * .1, W * .9), rand(H * .16, H * .6)];
        if (margin > 130) {
            x = rand(margin * .2, margin * .9);
            if (Math.random() < .5) x = W - x;
            y = rand(H * .14, H * .52);
        }
        launch(x + rand(-30, 30), H - 90, x, y, anyShell(small ? rand(42, 66) : rand(70, 118)));
    }

    // ---------- elements ----------

    const stars = make('div', 'ny-layer ny-stars');
    const skyCanvas = make('canvas', 'ny-layer ny-fireworks');
    const trailCanvas = make('canvas', 'ny-layer ny-trail');
    const scene = make('div', 'ny-scene');
    const sky = skyCanvas.getContext('2d');
    const trail = trailCanvas.getContext('2d');
    document.body.prepend(stars, skyCanvas);
    document.body.append(scene, trailCanvas);

    const countdown = document.createElement('p');
    countdown.className = 'ny-countdown';
    countdown.setAttribute('role', 'timer');
    header.append(countdown, ...NOTE.map((html) => {
        const p = document.createElement('p');
        p.className = 'ny-note';
        p.innerHTML = html;
        return p;
    }));

    function build() {
        W = root.clientWidth;
        H = innerHeight;
        small = W < 700 || H < 500;
        margin = (W - box.offsetWidth) / 2;
        const tight = margin < 150; // no room for the Needle beside the list
        const h = small ? 132 : 188;
        const hill = h - (small ? 30 : 42);
        const base = hill + 6;
        const ground = (x) => hill + (small ? 5 : 9) * Math.sin(x / (small ? 120 : 300) + 2.2);
        const layer = (svg) => `<svg width="${W}" height="${h}" style="left:0;top:0">${svg}</svg>`;

        const ratio = Math.min(2, devicePixelRatio || 1);
        for (const ctx of [sky, trail]) {
            ctx.canvas.width = W * ratio;
            ctx.canvas.height = H * ratio;
            ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
            ctx.lineCap = 'round';
        }

        const tall = tight ? h - 8 : Math.min(H * .68, margin * 3.1);
        const foot = tall / NEEDLE.height;
        const needleX = tight ? W - (small ? 24 : 42) : margin * .5;
        const needleTop = base - tall + 4;

        const mountainX = small ? W - 84 : W - (tight ? 170 : Math.max(150, margin * .55));
        const mountain = small ? [190, 62] : [430, 132];

        const scale = small ? .42 : .6;
        const truckWidth = TRUCK.width * scale;
        const truckX = tight ? (small ? 16 : 34) : Math.min(W - 190, W * .8);
        const truckY = ground(truckX + truckWidth / 3) - (TRUCK.height - 5) * scale;

        // The crowd fills the hill between the Needle and the truck.
        const random = sequence(9);
        const [from, to] = tight ? [truckX + truckWidth + 16, needleX - 24] : [margin * .9, truckX - 12];
        let crowd = '';
        for (let x = from, i = 0; x < to; i++) {
            const pose = ['', 'sparkler', '', 'wave', '', ''][i % 6];
            crowd += person(x, ground(x) + 3, (small ? .72 : 1) * (.88 + random() * .24), pose);
            x += (small ? 15 : 24) + random() * (small ? 22 : 40);
        }
        let slope = `M0 ${h}`;
        for (let x = 0; x <= W + 12; x += 12) slope += `L${x} ${n1(ground(x))}`;

        root.style.setProperty('--scene', `${h}px`);
        scene.innerHTML = layer(rainier(mountainX, base, ...mountain) + city(base, small ? .62 : 1))
            + needleArt(tall, needleX - NEEDLE.width / 2 * foot, needleTop)
            + layer(`<path d="${slope}V${h}Z" fill="${HILL}"/>${crowd}`)
            + truckArt(scale, truckX, truckY);
        const dot = sequence(31);
        stars.innerHTML = `<svg width="${W}" height="${H}">${Array.from({ length: Math.round(W / 16) }, () => `<circle cx="${n1(dot() * W)}" cy="${n1(dot() * H * .7)}" r="${n1(.5 + dot() * .8)}" fill="#fff" opacity="${n1(.25 + dot() * .5)}"/>`).join('')}</svg>`;

        needle = {
            x: needleX,
            top: H - h + needleTop,
            foot,
            elevator: scene.querySelector('.ny-elevator'),
            // Keeps its place when the page is rebuilt.
            height: needle ? needle.height : 0,
        };

        // Fireworks are fainter behind the list so they never compete with the text.
        const [left, right] = [box.offsetLeft - 10, box.offsetLeft + box.offsetWidth + 10];
        fade = 'rgba(0,0,0,.6)';
        if (margin > 90) {
            fade = sky.createLinearGradient(left, 0, right, 0);
            for (const [at, a] of [[0, 0], [.09, .72], [.91, .72], [1, 0]]) fade.addColorStop(at, `rgba(0,0,0,${a})`);
        }

        fireworks = [];
        sparks = [];
        if (still) {
            moveElevator(1);
            stillLife();
        }
    }

    // ---------- motion ----------

    let nextShow = .3;
    let partyUntil = 0;
    let finale = 0;

    // Scroll position sets where the elevator is headed; `ease` is how much of the
    // remaining way it covers this frame.
    function moveElevator(ease) {
        const max = root.scrollHeight - innerHeight;
        const goal = max > 0 ? Math.min(1, Math.max(0, scrollY / max)) : 0;
        needle.height += (goal - needle.height) * ease;
        needle.elevator.setAttribute('transform', `translate(0 ${n1(570 - 440 * needle.height)})`);
    }

    function runShow() {
        // The Needle's show starts when the elevator reaches the top, and again each
        // time it returns there.
        if (needle.height < .9) finale = 0;
        else if (needle.height > .985 && !finale) finale = clock + 9;
        if (clock < nextShow) return;
        const party = clock < partyUntil;
        if (clock < finale) {
            needleShow();
            nextShow = clock + .95;
            return;
        }
        if (party || Math.random() < .3) needleShow();
        if (!party || Math.random() < .8) skyShow();
        nextShow = clock + (party ? .5 : small ? 2.3 : 1.5);
    }

    function drawFireworks() {
        sky.clearRect(0, 0, W, H);
        const done = fireworks.filter((f) => clock - f.born >= f.life);
        fireworks = fireworks.filter((f) => clock - f.born < f.life);
        for (const f of done) if (f.then) f.then();
        for (const f of fireworks) f.draw(f, clock - f.born);
        if (!fireworks.length) return;
        sky.globalAlpha = 1;
        sky.globalCompositeOperation = 'destination-out';
        sky.fillStyle = fade;
        sky.fillRect(0, 0, W, H);
        sky.globalCompositeOperation = 'source-over';
    }

    // With reduced motion: three fireworks, held still.
    function stillLife() {
        const spots = margin > 130
            ? [[margin * .5, H * .16, 90], [W - margin * .5, H * .26, 110], [W - margin * .3, H * .5, 70]]
            : [[W * .82, H * .2, 58], [W * .3, H * .42, 50]];
        fireworks = [];
        clock = 0;
        if (lit) {
            spots.forEach(([x, y, radius], i) => burst(x, y, { kind: ['peony', 'willow', 'ring'][i], radius, color: COLORS[i][0], core: COLORS[i][1] }));
        }
        clock = .8;
        drawFireworks();
    }

    let trailClear = true;
    function drawTrail(dt) {
        if (!sparks.length && trailClear) return;
        trailClear = !sparks.length;
        trail.clearRect(0, 0, W, H);
        sparks = sparks.filter((p) => (p.age += dt) < p.life);
        trail.lineWidth = 1.3;
        for (const p of sparks) {
            p.vy += 70 * dt;
            p.x += p.vx * dt;
            p.y += p.vy * dt;
            trail.globalAlpha = 1 - p.age / p.life;
            trail.strokeStyle = p.color;
            trail.beginPath();
            trail.moveTo(p.x, p.y);
            trail.lineTo(p.x - p.vx * .09, p.y - p.vy * .09);
            trail.stroke();
        }
    }

    // ---------- countdown ----------

    // ?newyear=midnight starts ten seconds before midnight, to preview the moment.
    const ahead = new URLSearchParams(location.search).get('newyear') === 'midnight' ? MIDNIGHT - 10000 - Date.now() : 0;
    let secondsLeft = null;
    function tick() {
        const was = secondsLeft;
        secondsLeft = Math.ceil((MIDNIGHT - Date.now() - ahead) / 1000);
        if (secondsLeft === was) return;
        if (secondsLeft <= 0) {
            countdown.textContent = 'Happy New Year, Ballard!';
            // A big show at midnight, and a short one for anyone arriving later.
            if (was === null) partyUntil = clock + 5;
            else if (was > 0) partyUntil = clock + 20;
            return;
        }
        // The whole wait in each unit, leaving out any that would be zero.
        const amounts = [['hour', 3600], ['minute', 60], ['second', 1]]
            .map(([unit, size]) => [unit, Math.floor(secondsLeft / size)])
            .filter(([, n]) => n > 0)
            .map(([unit, n]) => `${n.toLocaleString('en-US')} ${unit}${n === 1 ? '' : 's'}`);
        const last = amounts.pop();
        countdown.textContent = `2027 is in ${amounts.length ? `${amounts.join(', ')} or ` : ''}${last}!`;
    }

    // ---------- pointer ----------

    let from = null;
    addEventListener('pointermove', (e) => {
        if (still || !lit || e.pointerType === 'touch') return;
        const to = { x: e.clientX, y: e.clientY };
        from = from || to;
        const dist = Math.hypot(to.x - from.x, to.y - from.y);
        if (dist < 6) return;
        const count = Math.min(14, Math.floor(dist / 6));
        for (let i = 0; i < count; i++) {
            sparks.push({
                x: from.x + (to.x - from.x) * i / count, y: from.y + (to.y - from.y) * i / count,
                vx: rand(-42, 42), vy: rand(-42, 42), age: 0, life: rand(.35, .9), color: pick(GOLD),
            });
        }
        from = to;
    }, { passive: true });
    root.addEventListener('pointerleave', () => { from = null; });
    // A click or tap on the background sets one off right there.
    document.addEventListener('click', (e) => {
        if (still || !lit || e.target.closest('a, button, summary, input, .subscribe-panel')) return;
        burst(e.clientX, e.clientY, anyShell(small ? 60 : 90));
    });

    // ---------- fireworks on/off, remembered for this visitor ----------

    const KEY = 'newyear-fireworks-off';
    let lit = true;
    try { lit = localStorage.getItem(KEY) !== '1'; } catch (e) { /* storage blocked */ }
    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'ny-toggle';
    const label = () => { toggle.textContent = lit ? 'Turn off the fireworks' : 'Turn on the fireworks'; };
    label();
    toggle.addEventListener('click', () => {
        lit = !lit;
        label();
        fireworks = [];
        sparks = [];
        sky.clearRect(0, 0, W, H);
        trail.clearRect(0, 0, W, H);
        if (still) stillLife();
        try { localStorage.setItem(KEY, lit ? '0' : '1'); } catch (e) { /* storage blocked */ }
    });
    [...document.querySelectorAll('.author-info')].pop().append(toggle);

    // ---------- start ----------

    tick();
    setInterval(tick, 200);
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
        addEventListener('scroll', () => moveElevator(1), { passive: true });
    } else {
        let last = performance.now();
        const frame = (t) => {
            const dt = Math.min(.05, Math.max(0, (t - last) / 1000));
            last = t;
            clock += dt;
            moveElevator(1 - Math.exp(-5 * dt));
            if (lit) {
                runShow();
                drawFireworks();
                drawTrail(dt);
            }
            requestAnimationFrame(frame);
        };
        requestAnimationFrame(frame);
    }

    // A tab left open past the end date goes back to the normal page by itself.
    if (window.newYearEnds) {
        const expire = () => { if (Date.now() >= window.newYearEnds) location.reload(); };
        document.addEventListener('visibilitychange', expire);
        setInterval(expire, 60000);
    }
})();
