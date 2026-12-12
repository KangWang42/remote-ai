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
            const expected = getComputedStyle(probe).color;
            const actual = getComputedStyle(document.querySelector(selector))[property];
            // Pond lets moving fish show through the header using the same chat colour.
            if (skin === 'pond' && token === 'chat-bg' &&
                actual === expected.replace('rgb(', 'rgba(').replace(')', ', 0.88)')) continue;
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
