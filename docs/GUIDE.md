# megabooker: the illustrated guide

This guide is for people who do not write code. Each step is short. Pictures show what you
should see. The pictures use a demo setup: a sample cinema and movie, no real account, no real
booking.

![How megabooker works, in 7 steps](images/how-it-works.png)

---

## 1. What this does

New movies sell out fast. megabooker waits for Megabox to open ticket sales for the movie you
choose. When sales open, it picks the best seats for your whole group and holds them in about
two seconds. Then it pays with your card, or it waits for you to pay. Either way, your phone rings
to tell you. You set it up once, turn it on, and leave the computer running.

> **Please read.** Megabox's rules do not allow booking programs. Use this only for yourself, for
> fun and learning. You are responsible for what happens (for example, a cancelled booking or a
> blocked account). Never use it to resell tickets.

---

## 2. What you need

- **A computer** (Windows or Mac) that can stay on until the tickets go on sale.
- **KakaoTalk** on your phone. You log in to Megabox with it.
- **A Megabox account linked to Kakao.** On the Megabox website go to
  나의 메가박스 > 개인정보 수정 > 간편로그인 연동 and link Kakao. You only do this once.
- **A JoongAng PAY card (optional).** Only needed if you want megabooker to pay for you.
  Without it, megabooker holds the seats and you pay yourself.
- **A phone alarm app.** megabooker can wake you with **Pushover** (free 30-day trial) or
  **ntfy** (free). Install one on your phone.

---

## 3. Install

You type a few lines into a **terminal**. A terminal is a window where you type commands
instead of clicking. You only need it for installing and for a few checks.

![Installing megabooker](images/term-01-install.gif)

### On Windows

1. Install **Python** from [python.org](https://www.python.org/downloads/). In the installer,
   tick **"Add python.exe to PATH"**. (Python is the language megabooker is written in.)
2. Install **Git** from [git-scm.com](https://git-scm.com/download/win). Click "Next" on every
   screen. (Git downloads the program for you.)
3. Open the Start menu, type **PowerShell** and open it. This is your terminal.
4. Copy these three lines into it, one at a time, and press Enter after each:

   ```
   git clone https://github.com/mahi97/megabox-booker.git
   cd megabox-booker
   python install.py
   ```

5. Wait until it says **done. Next:**. It downloads about 600 MB, so it can take a few minutes.

From now on, on Windows you start the program with **`.venv\Scripts\megabooker`**.

### On Mac

1. Install **Python** from [python.org](https://www.python.org/downloads/) (version 3.11 or newer).
2. Open **Terminal** (press Cmd + Space, type "Terminal", press Enter).
3. Copy these three lines into it, one at a time, and press Enter after each.
   If your Mac asks to install "command line developer tools" (this includes Git), click
   **Install**, wait, and run the line again.

   ```
   git clone https://github.com/mahi97/megabox-booker.git
   cd megabox-booker
   python3 install.py
   ```

4. Wait until it says **done. Next:**.

From now on, on a Mac you start the program with **`.venv/bin/megabooker`**.

> In the rest of this guide we just write `megabooker`. Use the Windows or Mac version above.
> Always open the terminal **inside the megabox-booker folder** first (type `cd megabox-booker`).

---

## 4. Set up your booking in the browser

Start the settings page:

```
megabooker gui
```

Your web browser opens a page called **Megabooker**. It runs only on your own computer.
This is the **Setup** page the first time:

![The Setup page, first time](images/gui-01-setup-empty.png)

**Choose the cinema.** Type part of its name in **Search**, then pick it from the list.

![Picking the cinema](images/gui-02-pick-theater.gif)

**Choose the movie, the date, the hall and the tickets.**

1. Type part of the movie name in the movie search box. Click the movie in the list.
   The page says **"pinned"**: it now knows exactly which movie you mean. This works even
   before Megabox has published any showtimes.
2. Pick the date and press **add date**. A dot (●) means the cinema already shows movies that day.
3. Pick the kind of hall. **dolby** means Dolby Cinema, **imax** means IMAX, **any** means any hall.
4. Choose the number of tickets (at most 8).
5. **Payment**: "stop at payment" means megabooker holds the seats and lets you pay.
   "JoongAng Pay" means it pays for you.
6. **Alerts**: choose your phone alarm app (pushover or ntfy). "none" means no alarm.
7. Press **Validate and save**. You should see **saved** in green.

![Movie, date, hall, tickets and Save](images/gui-03-pick-movie.gif)

If you chose Pushover or JoongAng Pay, fill in the **Secrets** box at the bottom of the page.
After you save them they are never shown again, not even to you.

**Showtime rules** (optional): by default any start time is allowed, even after midnight
(Megabox writes 1 AM as "25:00"). To get an evening show only, set for example
Earliest start `17:00` and Latest start `23:00`.

**It works on a phone screen too:**

<img src="images/gui-08-phone.png" alt="The Setup page on a phone-sized screen" width="300">

**Want to see which seats it will pick?** Open the **Ranking** page and press **Show**.
Darker seats are better. Below the map you see the best seat groups for your tickets, best first.

![The Ranking page](images/gui-05-ranking.png)

---

## 5. Log in with KakaoTalk

megabooker needs to be logged in to your Megabox account to book. You never give it your
password. You confirm the login in KakaoTalk instead.

1. Open the **Login** page and press **Start Kakao QR login**.
2. After a few seconds a **QR code** and a **link** appear. (A QR code is a square barcode
   that your phone camera can read.)
3. Confirm the login in one of two ways:
   - **With a second screen:** in KakaoTalk tap 더보기 (More) > QR 스캔 (scan) and point your
     phone at the QR code on the computer.
   - **Phone only, the "나와의 채팅" trick:** press **copy** next to the link. Send the link to
     yourself in KakaoTalk: open the chat called **나와의 채팅** ("chat with myself"), paste the
     link, send it, then **tap the link inside KakaoTalk**. Confirm the login there.
     It must be opened inside KakaoTalk, not in another browser.
4. The page then says **saved session: yes**. Done.

The QR code is valid for about 5 minutes. If it runs out, a new one appears by itself.

![The Login page (this picture uses a fake DEMO QR code)](images/gui-04-login.png)

*The QR code and link in this picture are fake. They only lead to example.com.*

---

## 6. Check everything, then do a practice run

**Check.** In the terminal type:

```
megabooker doctor
```

Every line should say **ok**. **WARN** lines are hints. **FAIL** lines must be fixed. In the
picture below there are two hints: not logged in yet, and no phone alarm chosen.

![megabooker doctor](images/term-02-doctor.gif)

**See the best seats (optional):**

```
megabooker rank
```

![megabooker rank](images/term-03-rank.gif)

**Practice run.** This does everything except actually booking. It does not log in, does
not hold seats and does not pay:

```
megabooker dry-run
```

Look for the blue **SELECTED** line. It shows the showtime and seats megabooker would have taken.

![megabooker dry-run](images/term-04-dry-run.gif)

*In this real example the default rules allowed any start time, so it chose the 25:00 show
(1 AM), which had the best free seats. Set "Showtime rules" if you want a different time.*

---

## 7. Turn it on (Arm) and what happens on release day

Open the **Dashboard** page and press **Arm**. ("Arm" means: start waiting and book as soon as
tickets go on sale.) You can also type `megabooker arm` in the terminal.

![The Dashboard before arming](images/gui-06-dashboard.png)

Then:

- **Leave the computer on.** Turn off sleep mode. Keep it connected to the internet.
- megabooker checks every few seconds if the tickets are on sale. It also keeps you logged in.
- When sales open, it picks the best seats and holds them, usually in about 2 seconds.
- It pays (if you chose JoongAng Pay) or waits for you (if you chose "stop at payment").
- Your phone rings either way.
- It books **once**. After that it stops by itself.

To turn it off before the release, press **Disarm**.

To see what it is doing from the terminal: `megabooker status`.

![megabooker status and the rescue help](images/term-05-arm-status.gif)

---

## 8. If your phone says "NEEDS YOU"

Sometimes megabooker stops before paying and asks you. For example: you chose "stop at
payment", or the price looked unusual, or the PIN did not work. Your alarm then says
**"Megabox NEEDS YOU"** with the seats it is holding.

**The seats are held for you for about 20 minutes.** Don't panic.

1. Go to the computer and open the Megabooker page. A red **Rescue!** tab appears at the top.
2. It shows the seats, the show and the time left, and a picture of the page it is holding.
3. Choose a button:
   - **pay**: check the order and pay. Then type your 6-digit JoongAng Pay PIN in the PIN box
     and press **type this PIN**.
   - **extend**: ask Megabox for 5 more minutes.
   - **release**: let the seats go. Nothing is paid.
   - **quit**: stop megabooker.

![The Rescue panel (DEMO: example only, no real booking)](images/gui-07-rescue.png)

*Everything in this picture is a demo: there is no real booking behind it.*

---

## 9. After booking: cancelling

- Your booking appears on the Megabox website and app under 나의 메가박스 > 예매내역
  (my bookings), like any booking you make yourself.
- **You can cancel for free until 20 minutes before the show.** Cancel on the Megabox website
  or app, or in the terminal, for example `megabooker cancel F19 2026.12.20` (a seat and the date).
- megabooker will not book again by itself. If you want another booking later, ask someone
  technical to reset it (see [Safety design](REFERENCE.md#safety-design) in the reference).

---

## 10. Questions and safety

**Is this allowed?** Megabox's rules forbid booking programs. Use it only for yourself, never to
resell tickets. It books at most once per run, for one account, max 8 tickets.

**Does it know my password?** No. You log in through KakaoTalk. Your JoongAng PAY PIN is only
stored if you type it into the Secrets box.

**Never share your `state` folder.** It is inside the megabox-booker folder. It holds your
login, your PIN and your alarm keys. Do not send it to anyone, do not upload it, and do not post
screenshots of it.

**Can I close the browser page?** Yes, after you press Arm. But keep the computer and the
terminal window running.

**My computer went to sleep.** Then megabooker was paused too. Turn off sleep before release day.

**The practice run picked a strange time.** Set "Showtime rules" on the Setup page (for example
Earliest start 17:00, Latest start 23:00) and save.

**I see "not logged in" in the Dashboard or in doctor.** Do the Login step again.

**Where can I read more?** The [reference](REFERENCE.md) has every detail,
[TESTING.md](TESTING.md) has a step-by-step test for a new computer, and the
[README](../README.md) links to everything else (AI agents, contributing, other cinemas).
