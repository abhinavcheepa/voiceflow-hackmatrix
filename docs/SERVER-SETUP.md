# App ko AWS server par le jaana

Abhi app laptop se chalti hai. Server par jaane ke baad laptop band ho tab bhi site, WhatsApp aur phone calling chalte rahenge.

## Kharcha

| Server (Lightsail, Mumbai) | Mahina | Kis ke liye |
|---|---|---|
| **4 GB RAM, 2 CPU, 80 GB (yahi lo)** | $24 + tax | 3 WhatsApp numbers tak |
| 8 GB RAM, 2 CPU, 160 GB | $44 + tax | baad mein, jab numbers badhein |

2 GB wala mat lena: laptop par app aur 3 WhatsApp sessions lagbhag 3 GB le rahe hain.

- Free credits Lightsail par chalte hain. $100 credit mein 4 GB wala server lagbhag 4 mahine chalega.
- Credits sirf naye AWS account ko milte hain. Pehle **Billing → Credits** mein dekho ki kitne hain.
- **Dhyan do:** Free plan 6 mahine baad, ya credits khatam hone par, band ho jata hai aur AWS account rok deta hai. Usse pehle account ko Paid plan par karna hoga, warna site band ho jayegi.

Daam: [Lightsail plans](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-bundles.html) · Credits: [Lightsail aur EC2](https://aws.amazon.com/free/compute/lightsail-vs-ec2/), [Free plan ke niyam](https://aws.amazon.com/free/faqs/)

## Aapke steps (apne Chrome mein)

1. **Billing → Credits** kholo aur dekho ki credit kitna hai.
2. **Billing → Budgets** mein $30 mahine ka budget alert laga do, taaki kharcha badhe to email aaye.
3. `lightsail.aws.amazon.com` kholo → **Create instance**.
   - Region: **Mumbai (ap-south-1)**
   - Platform: **Linux/Unix** → **OS Only** → **Ubuntu 24.04 LTS**
   - SSH key: **Download default key**. Ye file kisi ko mat bhejna, chat mein bhi nahi.
   - Plan: **$24 (4 GB RAM)**
   - Naam: `voiceflow` → **Create instance**
4. Server "Running" ho jaye to use kholo → **Networking**:
   - **Attach static IP** (server ke saath juda rahe to free hai)
   - **IPv4 Firewall → Add rule → HTTPS** (22 aur 80 pehle se khule hote hain)
5. **Snapshots** tab mein **Automatic snapshots** chalu karo. Ye roz ka backup hai aur iska thoda alag kharcha hai.
6. Mujhe do cheezein batao: server ka **static IP**, aur key file laptop par **kahan save hai** (sirf jagah, file ke andar ka text nahi).

## Uske baad (Claude karega)

Pehle 3 steps mein laptop wali site chalti rehti hai.

```bash
ssh -i KEY ubuntu@IP "git clone --depth 1 https://github.com/abhinavcheepa/voiceflow-hackmatrix.git voiceflow"
bash deploy/move.sh IP KEY settings                    # backend/.env, isme API keys hain
ssh -i KEY ubuntu@IP "bash voiceflow/deploy/setup.sh"   # Docker, HTTPS, auto-restart; aakhir mein naya link dikhata hai
bash deploy/move.sh IP KEY recordings
```

Phir laptop ki app band karke:

```bash
bash deploy/move.sh IP KEY databases                   # purane email aur password se hi login hoga
```

Aakhir mein aap naye link par login karke har WhatsApp number ka **QR dobara scan** karoge. Laptop aur server ko ek saath WhatsApp par mat chalana, warna customer ko do-do jawab jayenge.

## Jaan lene wali baatein

- Naya link `https://voiceflow.<ip>.sslip.io` jaisa hoga. Apna domain lo to: `bash deploy/setup.sh app.aapkadomain.com`.
- Purana ngrok link laptop ka hai. Server par jaane ke baad customers ko naya link dena hoga.
- Plivo ka number server ke baad jodo, taaki Answer URL ek hi baar daalna pade.
- Koi dikkat aaye to laptop par sab kuch waisa hi rehta hai: server ka WhatsApp band karo aur laptop ki app wapas chalu karo. Server par tab tak aaye naye messages laptop par nahi honge.
- Update: `ssh -i KEY ubuntu@IP "cd voiceflow && git pull && bash deploy/setup.sh"`.
