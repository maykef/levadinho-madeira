# SIMplifica booking: how it works (as of Sept 2026)

Researched 2026-09-30 (agent B). Everything was accessed 2026-09-30.

The official texts don't publish a step-by-step flow with screenshots. The portal offers **tutorial videos** (EN
for tourists, PT for residents) and a short help FAQ. The steps below combine the official items (VERIFIED)
with the Visit Madeira 2026 blog, which comes from the tourism board and counts as semi-official, and
walkmeguide (SINGLE) for button labels.

## Sources

| Key | Source |
|---|---|
| SIMP | Service page: https://simplifica.madeira.gov.pt/services/78-82-259 (service name "Pagamento de Taxas para acesso aos Percursos Pedestres Classificados"; tabs Geral / Entidades / Legislação / Custos / Contactos / Ver disponibilidade; button **"Solicitar"**) |
| VID-EN | Official tutorial for tourists and non-residents: https://simplifica.madeira.gov.pt/arquivo/percursos%20pedestres%20_ING_FINAL.mp4 |
| VID-PT | Official tutorial for residents: https://simplifica.madeira.gov.pt/arquivo/percursos%20pedestres%20_PT.mp4 |
| VID-REG | Official registration video (help FAQ "Como posso fazer o registo no portal?"): https://simplifica.madeira.gov.pt/arquivo/registo.mp4 |
| HELP-PAY | Help FAQ "Que meios de pagamento estão disponíveis?": "Estão disponíveis os pagamentos por Multibanco, Cartão de crédito e MBWay." https://simplifica.madeira.gov.pt/help/Pagamentos |
| FAQ | IFCN FAQ (updated 2 Jun 2026), see permit_fees.md |
| P48 | Portaria 48/2026 (republished 801/2025), see permit_fees.md |
| VMB | Visit Madeira blog "Everything you need to know about hiking in Madeira in 2026" (updated 31 Aug 2026): https://visitmadeira.com/en/blog/visit-madeira/everything-you-need-to-know-about-hiking-in-madeira-in-2026/ |
| WMG | walkmeguide.com/pt/how-to-book-pr-hiking-simplifica (26 May 2026), SINGLE |

## Step by step

| # | Step | Detail | Status |
|---|---|---|---|
| 1 | Open the service page | https://simplifica.madeira.gov.pt/services/78-82-259. The portal is Portuguese-first, with a Google-Translate widget. "Ver disponibilidade" shows slot availability | VERIFIED (SIMP) |
| 2 | Log in or create an account | VMB: "Reservations require an active account, even for individual hikers." Registration by email is shown in VID-REG. Residents can register with the citizen card | VERIFIED (VMB + VID-REG). Account type "Pessoa Singular", password rules and the "email instead of a foreign phone" advice come from Levadinho's existing `simplifica-from-abroad.html` (not re-verified: SINGLE) |
| 3 | Choose the trail by PR code | For PR1 there are **two separate products**: "PR 1 … bidirecional entre o Pico do Areeiro e o Miradouro da Pedra Rija, ao km 1,2. Não permite aceder ao Pico Ruivo" (€4.50) and "PR 1 … (Pico do Areeiro – Pico Ruivo) incluindo o PR 1.1 e PR 1.2 – exclusivamente unidirecional…" (€10.50) | VERIFIED (SIMP) |
| 4 | Choose the date and 30-min entry slot, then press "Solicitar" | Same day and next day allowed if there are places (FAQ 1.5). Full slots lock (FAQ 1.8). Slot length 30 min (VMB). "Solicitar" label (WMG) | VERIFIED / label SINGLE |
| 5 | Enter the hikers | Email, NIF (tax number, only if you want an invoice with one), number of walkers split into residents and non-residents, then **"Seguinte"**. Everyone goes on the booking, including exempt children 12 and under, residents and ≥60% disability plus guardian (FAQ 1.4, 2.7–2.9) | Rule VERIFIED; field labels SINGLE (WMG) |
| 6 | Add more trails to the same booking to get the day/3-day/7-day rate | No separate pass product; the cheapest combination is applied automatically at the end (SIMP "Nota informativa 1"; FAQ 2.2). PR1 is never included (FAQ 2.4) | VERIFIED |
| 7 | Pay | Official list: **Multibanco (ATM reference), credit card, MB WAY** (HELP-PAY). WMG also lists Google Pay, Apple Pay and debit card. Multibanco and MB WAY need a Portuguese bank, so visitors should use a card | Official list VERIFIED; wallets SINGLE (WMG) |
| 8 | Receive the ticket | Payment produces "um comprovativo de pagamento e um bilhete digital" (a payment receipt and a digital ticket), to show at the trail, at control equipment or when IFCN staff ask (P48 art. 7.º n.º 1 a). Tickets and invoice arrive by email (FAQ 3.9). WMG says the ticket has a QR code checked at the trail entrance or along the trail (SINGLE). Keep it offline on your phone or print it (VMB) | VERIFIED |
| 9 | On the day | Enter within your slot, with about 15 min tolerance (FAQ 1.3). Full PR1: start at Pico do Areeiro, not at the Pedra Rija gate (FAQ 5.2) | VERIFIED |

## Changes, reschedules and refunds

- **You can't change a booking yourself for personal reasons.** Rescheduling or cancelling at your own
  initiative loses the full amount (P48 art. 11.º n.º 3; FAQ 3.1–3.3; SIMP "ATENÇÃO").
- **When IFCN closes the trail**, email helpdesk.ifcn@madeira.gov.pt within 10 working days of the booked
  date. Ask for a new date (within 1 year) or a full refund (P48 art. 11.º; FAQ 3.4–3.8).
- **The contact centre (800 29 90 90) can't change or refund** paid bookings (SIMP).

## The PR1 Pedra Rija trap (VERIFIED: FAQ 5.7, 5.8; IFCN AVISOS reopening notice)

- A €4.50 "Pedra Rija" ticket is limited to Areeiro ↔ Pedra Rija and back. It does **not** allow the full
  traverse.
- There is **no conversion or upgrade**. To walk to Pico Ruivo you must buy a new €10.50 ticket, and the
  €4.50 is not refunded.
- The €10.50 ticket includes PR1.1 and PR1.2 (and PR1.3 when fully reopened) for the descent (FAQ 5.6).

## Common problems (with official answers where they exist)

| Symptom | Cause / fix | Source |
|---|---|---|
| Trail not in the list | It is non-classified, classified but managed by another body (PR3, PR3.1, PR4, PR23), or **closed** today | FAQ 1.7 (VERIFIED) |
| Slot greyed out or can't be booked | That slot's capacity is reached; pick another | FAQ 1.8 (VERIFIED) |
| Email says "reserva cancelada por inatividade/falta de pagamento" (booking cancelled for inactivity/non-payment) but you have tickets | It is usually an earlier, unfinished attempt. Compare the reference numbers. If they match your tickets, forward the email to IFCN | SIMP alert; FAQ 3.9 (VERIFIED) |
| Card declined, errors on the portal | IFCN doesn't run the portal. Contact the SIMplifica Contact Center: +351 800 29 90 90, WhatsApp +351 926 155 465, 800299090@madeira.gov.pt, working days 9–18 h | FAQ 1.6 (VERIFIED) |
| Portal won't load from abroad / VPN | Turn off the VPN, try mobile data or another browser | Levadinho `simplifica-from-abroad.html` (SINGLE, not official) |
| Foreign phone number rejected at sign-up | Register with email | Same (SINGLE) |
| Want the 3-day/7-day rate | Book all trails in one basket; there is no pass button | SIMP; FAQ 2.2 (VERIFIED) |
| Residents: "quota sold out" | The resident quota is separate; residents can also show the SIMplifica resident card + citizen card at the trail | IFCN AVISOS notice on the PR1 resident quota (VERIFIED) |

## Things NOT to claim

- "IFCN can issue permits manually." FAQ 1.4 says bookings are online only and not sold at IFCN premises.
- "Apple Pay not supported." Unverified either way; the official list names only Multibanco, card and MB WAY.
- "Under 12 free." The exemption is 12 and **under**.
