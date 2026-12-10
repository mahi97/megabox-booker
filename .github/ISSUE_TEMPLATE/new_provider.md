---
name: New provider (cinema or reservation site)
about: Propose or track support for another booking site
title: "[provider] "
labels: provider
---

See docs/EXTENDING.md first.

**Site**: name, country, URL

**Booking flow** (venue -> event -> session -> seat map -> hold -> pay), as far as you know:

**Seat map**: does it expose seat positions and aisle blocks? Any special click rules?

**Payment**: methods; is there a randomized keypad?

**Anti-bot / waiting room**: CAPTCHA, queue system, purchase limits (these must not be circumvented)

**Legal / terms**: does the site's ToS or local law (e.g. Korea's anti-macro rules for
performance and sports tickets) restrict this? Links:

**Evidence plan**: offline fixtures, dry run, hold + release, one refunded purchase.

- [ ] Personal, single-booking use only; no CAPTCHA/queue circumvention, no resale features.
