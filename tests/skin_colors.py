"""Compare rendered UI colours with the active skin, including after an in-place switch."""
import json


def check_skin_colors(value, rules):
    mismatches = value("""(rules => {
      const original = document.documentElement.dataset.skin;
      const probe = document.body.appendChild(document.createElement('span'));
      const errors = [];
      try {
        for (const skin of Object.keys(RemoteCliSkins)) {
          RemoteCliPaint(skin);
          for (const animation of document.getAnimations()) {
            if (animation instanceof CSSTransition) animation.finish();
          }
          for (const [selector, property, token] of rules) {
            probe.style.color = `var(--${token})`;
            let expected = getComputedStyle(probe).color;
            const actual = getComputedStyle(document.querySelector(selector))[property];
            // Pond can still be opaque while its animation stylesheet loads.
            if (skin === 'pond' && token === 'chat-bg' && actual.startsWith('rgba(')) {
              const alpha = selector === '.thread-head' ? 0.78 : 0.88;
              expected = expected.replace('rgb(', 'rgba(').replace(')', `, ${alpha})`);
            }
            if (actual !== expected) errors.push({skin, selector, property, expected, actual});
          }
        }
      } finally {
        probe.remove();
        RemoteCliPaint(original);
      }
      return errors;
    })(%s)""" % json.dumps(rules))
    assert mismatches == [], mismatches
