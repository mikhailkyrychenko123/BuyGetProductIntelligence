if (document.body.classList.contains('public-landing')) {
  const hero = document.querySelector('.story-frame');
  const registration = document.getElementById('registration');
  document.getElementById('storyRegistration').append(registration);
  registration.querySelector('button').textContent = 'Connect your store →';
  const links = document.querySelectorAll('#landingNav a');
  links[0].href = '#storyStores';
  links[1].href = '#storyCommission';
  links[2].href = '#layout-demo';
  const footer = document.querySelector('.landing-footer');
  footer.classList.add('story-footer');
  footer.innerHTML = '<a href="https://basturma.kiev.ua/">Basturma portfolio</a><a href="https://basturma.kiev.ua/buyget/nearby/">BuyGet Nearby</a>';
  const footerCard = document.createElement('div');
  footerCard.className = 'story-connect story-footer-connect';
  const footerForm = document.getElementById('registerForm').cloneNode(true);
  footerForm.id = 'footerRegisterForm';
  footerForm.setAttribute('aria-label', 'Connect your store');
  const footerStatus = document.createElement('p');
  footerStatus.id = 'footerRegisterStatus';
  footerStatus.setAttribute('role', 'status');
  footerCard.append(footerForm, footerStatus);
  footer.prepend(footerCard);
  if (document.body.classList.contains('story-light')) {
    const heading = document.createElement('h2');
    heading.textContent = 'Connect your store';
    footerCard.prepend(heading);
    footerForm.querySelectorAll('label').forEach((label) => {
      const caption = document.createElement('span');
      caption.textContent = label.firstChild.textContent;
      label.firstChild.replaceWith(caption);
    });
    footer.querySelectorAll(':scope > a').forEach((link) => link.remove());
    footer.insertAdjacentHTML('beforeend', `
      <div class="story-studio">
        <div class="story-studio-inner">
          <div class="story-studio-main">
            <nav class="story-studio-projects" aria-label="Our projects">
              <a href="#storyStart"><img src="https://app.basturma.kiev.ua/marketing/buyget-logo.png" alt="BuyGet Intelligence"></a>
              <span aria-hidden="true">×</span>
              <a class="story-studio-basturma" href="https://basturma.kiev.ua/">Basturma</a>
              <span aria-hidden="true">×</span>
              <a class="story-studio-nearby" href="https://basturma.kiev.ua/buyget/nearby/"><img src="https://basturma.kiev.ua/buyget/nearby/icon-192.png" alt=""><strong>BuyGet<br>Nearby</strong></a>
            </nav>
            <div class="story-studio-intro">
              <h2>Good taste.<br>Thoughtful commerce.</h2>
              <p>We bring the same care to great food and the e-commerce solutions we build.</p>
              <div class="story-studio-contact"><a href="mailto:mikhail.kyrychenko@gmail.com">Email ↗</a><a href="tel:+380672240904">+380 67 224 09 04</a></div>
            </div>
          </div>
          <svg class="story-studio-signature" viewBox="0 0 1100 72" aria-hidden="true">
            <path pathLength="1" d="M1 26H709c31 0 45-4 55-15 13-14 20-8 14 4-6 13-22 28-13 28 11 0 34-36 45-34 13 2-11 28-10 38 1 13 41-39 53-39 16 0-16 38-11 45 5 8 29-25 45-33 18-9 21 0 12 12-16 24-14 27 4 20 15-6 37-26 53-30 15-4 24 0 19 9-5 10-22 15-19 24 1 4 11 4 23 2l70-8 48-3"/>
          </svg>
        </div>
      </div>`);
  }
  if (document.body.classList.contains('story-graphite-light')) {
    const studios = footer.querySelector('.story-studio-projects');
    studios.innerHTML = `
      <a class="studio-buyget" href="https://basturma.kiev.ua/buyget/" aria-label="BuyGet Intelligence"><img src="https://basturma.kiev.ua/assets/illustrations/buyget-wordpress-icon.jpg" alt="BuyGet Intelligence"></a>
      <span aria-hidden="true">×</span>
      <a class="studio-basturma" href="https://basturma.kiev.ua/" aria-label="Basturma"><img src="https://basturma.kiev.ua/assets/illustrations/basturma-logo.png" alt="Basturma"></a>
      <span aria-hidden="true">×</span>
      <a class="studio-nearby" href="https://basturma.kiev.ua/buyget/nearby/" aria-label="BuyGet Nearby"><img src="mob-logo.png" alt="BuyGet Nearby"></a>`;
    const intro = footer.querySelector('.story-studio-intro');
    intro.innerHTML = `
      <div class="studio-title-row">
        <span class="icon-wrap" aria-hidden="true"><svg viewBox="0 0 24 24"><circle cx="8" cy="12" r="4.5"></circle><circle cx="16" cy="12" r="4.5"></circle><path d="M8 7.5c2 2.2 2 6.8 0 9M16 7.5c-2 2.2-2 6.8 0 9"></path></svg></span>
        <div class="section-heading"><small class="section-index">11 · JOINT PROJECTS</small><h2>Good taste.<br>Thoughtful commerce.</h2></div>
      </div>
      <p>We bring the same care to great food and the e-commerce solutions we build.</p>
      <div class="story-studio-contact"><a href="mailto:mikhail.kyrychenko@gmail.com">mikhail.kyrychenko@gmail.com ↗</a><a href="tel:+380672240904">+380 67 224 09 04</a></div>`;
  }
  document.getElementById('storyOccasions').after(footer);
  const signature = footer.querySelector('.story-studio-signature');
  if (signature && 'IntersectionObserver' in window) {
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) return;
      signature.classList.add('is-drawing');
      observer.disconnect();
    }, {threshold: .45});
    observer.observe(signature);
  }
  const start = document.getElementById('storyStart');
  const header = document.querySelector('body > header');
  const heading = document.getElementById('storyTitle');
  const subtitle = document.getElementById('storySubtitle');
  const messages = [
    ['See what sells together.', 'Connect your store. Discover what shoppers pair with your products.'],
    ['Find stores that fit.', 'Connect with merchants whose products complement yours.'],
    ['Earn from every good match.', 'Show relevant partner offers and earn commission on qualifying purchases.'],
    ['Find partner products.', 'Search approved catalogs and choose offers that complement your products.'],
    ['Recommend by occasion.', 'Help shoppers find relevant partner offers for the occasion they have in mind.'],
    ['See what customers value.', 'Use shopper engagement and purchase data to find which recommendations work for your store.'],
  ];
  const updateHeader = () => header.classList.toggle('story-past-hero', start.getBoundingClientRect().bottom < header.offsetHeight + 16);
  addEventListener('scroll', updateHeader, {passive:true});
  updateHeader();
  if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
    const copies = document.querySelectorAll('#storyStores .story-copy');
    const commission = document.getElementById('storyCommission');
    const titles = [commission.querySelector('h2').textContent, 'Turn partner picks into revenue.', 'Earn when shoppers find the right offer.'];
    const rotation = [
      ['storyAnalytics', ['Build bundles with evidence.', 'See what shoppers save together.', 'Learn from shopper activity.'], 'analytics'],
      ['storyOccasions', ['Give shoppers a reason to explore.', 'Let the occasion guide the offer.', 'Recommend products for the moment.'], 'occasions'],
    ];
    function sectionProgress(section, frame) {
      return clamp(-section.getBoundingClientRect().top / Math.max(1, section.offsetHeight - frame.offsetHeight));
    }
    const clamp = (value) => Math.max(0, Math.min(1, value));
    const slide = hero.querySelector('.story-slide');
    const art = ['story-stores.png', 'story-commission.png', 'story-demo.png'];
    let pending = false;
    function draw() {
      pending = false;
      const distance = Math.max(1, start.offsetHeight - hero.offsetHeight);
      const progress = clamp(-start.getBoundingClientRect().top / distance);
      const wash = progress * progress * (3 - 2 * progress);
      hero.style.setProperty('--graphite', wash);
      hero.style.setProperty('--story-opacity', 1 - .76 * wash);
      const graphite = wash >= .53;
      hero.classList.toggle('story-graphite', graphite);
      header.classList.toggle('story-graphite', graphite);
      const step = progress * (messages.length - 1);
      const index = Math.round(step);
      const scene = clamp((progress - .12) / .88) * 3;
      const frame = Math.min(2, Math.floor(scene));
      const portion = scene - frame;
      slide.style.backgroundImage = 'url(' + art[frame] + ')';
      const blend = frame === 2 ? clamp(portion * 2) : clamp(Math.min(portion * 3, (1 - portion) * 3));
      slide.style.opacity = blend;
      if (heading.textContent !== messages[index][0]) {
        [heading.textContent, subtitle.textContent] = messages[index];
      }
      hero.style.setProperty('--seam', clamp((progress - .80) / .20));
      const commissionProgress = sectionProgress(commission, commission.firstElementChild);
      commission.style.setProperty('--sage-level', commissionProgress);
      commission.querySelector('h2').textContent = titles[Math.min(2, Math.floor(commissionProgress * 3))];
      for (const [id, headings, name] of rotation) {
        const section = document.getElementById(id);
        const frame = section.firstElementChild;
        const progress = sectionProgress(section, frame);
        const step = progress * 2;
        const index = Math.min(1, Math.floor(step));
        const art = frame.querySelector('.story-scene-art');
        art.style.backgroundImage = 'url(story-' + name + '-' + (index + 1) + '.png)';
        art.firstElementChild.style.backgroundImage = 'url(story-' + name + '-' + (index + 2) + '.png)';
        art.firstElementChild.style.opacity = step - index;
        frame.style.setProperty('--sage-level', (name === 'analytics' ? .24 : .68) + progress * (name === 'analytics' ? .44 : .32));
        frame.querySelector('h2').textContent = headings[Math.round(step)];
      }
      for (const copy of copies) {
        const entry = clamp((innerHeight - copy.getBoundingClientRect().top) / (innerHeight * .52));
        copy.style.setProperty('--copy-opacity', entry);
        copy.style.setProperty('--copy-offset', (1 - entry) * 30 + 'px');
      }
    }
    function schedule() {
      if (!pending) {
        pending = true;
        requestAnimationFrame(draw);
      }
    }
    addEventListener('scroll', schedule, {passive:true});
    addEventListener('resize', schedule);
    draw();
  }
}

const feedDemo = document.querySelector('[data-feed-demo]');
if (feedDemo) {
  const tabs = [...feedDemo.querySelectorAll('[data-feed-mode]')];
  const panels = [...feedDemo.querySelectorAll('[data-feed-panel]')];
  const replay = feedDemo.querySelector('[data-feed-replay]');
  const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
  let activePanel = panels[0];
  let timer = 0;
  let typingTimer = 0;
  let hasEntered = false;

  function paint(panel, current) {
    const steps = [...panel.querySelectorAll('[data-feed-step]')];
    steps.forEach((step, index) => {
      step.dataset.feedState = index < current ? 'done' : index === current ? 'active' : 'waiting';
    });
    panel.querySelector('.feed-flow-progress span').style.width = `${Math.min(current + 1, steps.length) / steps.length * 100}%`;
  }

  function finish(panel) {
    const steps = [...panel.querySelectorAll('[data-feed-step]')];
    steps.forEach((step) => { step.dataset.feedState = 'done'; });
    panel.querySelector('.feed-flow-progress span').style.width = '100%';
    const search = panel.querySelector('[data-feed-search-input]');
    if (search) {
      search.value = 'partner offers';
      panel.querySelector('[data-feed-result-count]').textContent = '4 example offers';
      panel.querySelector('[data-feed-product-track]').dataset.searchReady = 'true';
    }
    panel.querySelector('.liquid-editor')?.setAttribute('data-code-ready', 'true');
  }

  function play(panel) {
    window.clearTimeout(timer);
    window.clearInterval(typingTimer);
    activePanel = panel;
    const steps = [...panel.querySelectorAll('[data-feed-step]')];
    if (reduceMotion) {
      finish(panel);
      return;
    }
    panel.querySelectorAll('[data-feed-step]').forEach((step) => { step.dataset.feedState = 'waiting'; });
    const search = panel.querySelector('[data-feed-search-input]');
    const productTrack = panel.querySelector('[data-feed-product-track]');
    if (search) {
      search.value = '';
      productTrack.removeAttribute('data-search-ready');
      panel.querySelector('[data-feed-result-count]').textContent = 'Searching partner feeds…';
    }
    const liquidEditor = panel.querySelector('.liquid-editor');
    liquidEditor?.removeAttribute('data-code-ready');

    let current = 0;
    const durations = panel.dataset.feedPanel === 'shopify' ? [2400, 2900, 3000, 3500] : [2300, 2800, 5400, 3500];
    const advance = () => {
      if (document.hidden) {
        timer = window.setTimeout(advance, 400);
        return;
      }
      if (current >= steps.length) {
        finish(panel);
        return;
      }
      paint(panel, current);
      if (search && current === 2) {
        const query = 'partner offers';
        let index = 0;
        typingTimer = window.setInterval(() => {
          search.value = query.slice(0, ++index);
          if (index >= query.length) {
            window.clearInterval(typingTimer);
            panel.querySelector('[data-feed-result-count]').textContent = '4 example offers';
            productTrack.dataset.searchReady = 'true';
          }
        }, 72);
      }
      if (liquidEditor && current === 2) liquidEditor.dataset.codeReady = 'true';
      const delay = durations[current++];
      timer = window.setTimeout(advance, delay);
    };
    advance();
  }

  tabs.forEach((tab) => tab.addEventListener('click', () => {
    const mode = tab.dataset.feedMode;
    tabs.forEach((item) => item.setAttribute('aria-selected', String(item === tab)));
    panels.forEach((panel) => { panel.hidden = panel.dataset.feedPanel !== mode; });
    const panel = panels.find((item) => item.dataset.feedPanel === mode);
    if (hasEntered) play(panel);
    else activePanel = panel;
  }));

  replay.addEventListener('click', () => play(activePanel));
  if ('IntersectionObserver' in window && !reduceMotion) {
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting && !hasEntered) {
        hasEntered = true;
        play(activePanel);
        observer.disconnect();
      }
    }, { threshold: .22 });
    observer.observe(feedDemo);
  } else {
    hasEntered = true;
    finish(activePanel);
  }
}
