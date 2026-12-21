// Mobile navigation toggle
const menuButton = document.querySelector(".menu-toggle");
const navigation = document.querySelector(".main-nav");

if (menuButton && navigation) {
  menuButton.addEventListener("click", () => {
    const isOpen = menuButton.getAttribute("aria-expanded") === "true";
    menuButton.setAttribute("aria-expanded", String(!isOpen));
    navigation.classList.toggle("is-open", !isOpen);
  });

  navigation.addEventListener("click", (event) => {
    if (event.target.closest("a")) {
      menuButton.setAttribute("aria-expanded", "false");
      navigation.classList.remove("is-open");
    }
  });
}

// Header elevation & golden scroll progress bar
const header = document.querySelector("[data-header]");
const progressBar = document.querySelector(".scroll-progress");

const updateScrollUI = () => {
  const scrollY = window.scrollY || document.documentElement.scrollTop;
  if (header) {
    header.classList.toggle("is-scrolled", scrollY > 18);
  }
  if (progressBar) {
    const docHeight = document.documentElement.scrollHeight - window.innerHeight;
    const ratio = docHeight > 0 ? Math.min(1, Math.max(0, scrollY / docHeight)) : 0;
    progressBar.style.transform = `scaleX(${ratio})`;
  }
};

window.addEventListener("scroll", updateScrollUI, { passive: true });
updateScrollUI();

// Scroll-triggered reveal animations
const revealElements = document.querySelectorAll(".reveal");
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

if (revealElements.length > 0) {
  if (reducedMotion.matches || !("IntersectionObserver" in window)) {
    revealElements.forEach((el) => el.classList.add("is-visible"));
  } else {
    const observer = new IntersectionObserver(
      (entries, obs) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            obs.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.08, rootMargin: "0px 0px -24px 0px" }
    );
    revealElements.forEach((el) => observer.observe(el));
  }
}

// Confirm destructive admin forms (CSP-safe replacement for inline onsubmit)
document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (!window.confirm(form.dataset.confirm)) {
      event.preventDefault();
    }
  });
});

// Fullscreen Lightbox for All-7-Photos Gallery
const lightbox = document.querySelector("[data-lightbox]");
const triggers = Array.from(document.querySelectorAll("[data-lightbox-trigger]"));

if (lightbox && triggers.length > 0) {
  const imgEl = lightbox.querySelector("[data-lightbox-img]");
  const titleEl = lightbox.querySelector("[data-lightbox-title]");
  const subtitleEl = lightbox.querySelector("[data-lightbox-subtitle]");
  const counterEl = lightbox.querySelector("[data-lightbox-counter]");
  const closeBtn = lightbox.querySelector("[data-lightbox-close]");
  const prevBtn = lightbox.querySelector("[data-lightbox-prev]");
  const nextBtn = lightbox.querySelector("[data-lightbox-next]");

  let activeIndex = 0;

  const renderLightbox = (index) => {
    activeIndex = (index + triggers.length) % triggers.length;
    const item = triggers[activeIndex];
    imgEl.src = item.dataset.src;
    imgEl.alt = item.dataset.title || "";
    titleEl.textContent = item.dataset.title || "";
    subtitleEl.textContent = item.dataset.subtitle || "";
    counterEl.textContent = `${String(activeIndex + 1).padStart(2, "0")} / ${String(triggers.length).padStart(2, "0")}`;
  };

  const openLightbox = (index) => {
    renderLightbox(index);
    lightbox.hidden = false;
    document.body.style.overflow = "hidden";
    closeBtn.focus();
  };

  const closeLightbox = () => {
    lightbox.hidden = true;
    document.body.style.overflow = "";
    if (triggers[activeIndex]) {
      triggers[activeIndex].focus();
    }
  };

  triggers.forEach((btn, idx) => {
    btn.addEventListener("click", () => openLightbox(idx));
  });
  closeBtn.addEventListener("click", closeLightbox);
  prevBtn.addEventListener("click", () => renderLightbox(activeIndex - 1));
  nextBtn.addEventListener("click", () => renderLightbox(activeIndex + 1));

  lightbox.addEventListener("click", (event) => {
    if (event.target === lightbox) {
      closeLightbox();
    }
  });

  document.addEventListener("keydown", (event) => {
    if (lightbox.hidden) {
      return;
    }
    if (event.key === "Escape") {
      closeLightbox();
    } else if (event.key === "ArrowRight") {
      renderLightbox(activeIndex + (document.documentElement.dir === "rtl" ? -1 : 1));
    } else if (event.key === "ArrowLeft") {
      renderLightbox(activeIndex + (document.documentElement.dir === "rtl" ? 1 : -1));
    }
  });
}
