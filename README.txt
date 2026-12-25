TARGS CODE v16 - নতুন কী
========================

১) Auto Reply (আপনার নিজের ইনবক্সে উত্তর)
   - @BotFather > /mybots > আপনার বট > Bot Settings > Business Mode (বা Secretary Mode) চালু করুন
   - Telegram Settings > Chat Automation (বা Telegram Business > Chatbots) > বটের username দিন
   - শুধু "Reply to messages" অনুমতি দিন। Gift, Stars বা profile-এর অনুমতি দেবেন না
   - বটে /assistant লিখুন: Rule যোগ করুন, যেমন   দাম, price => আমাদের প্যাকেজ ৳১০ থেকে
   - শুধু ADMIN_IDS-এর কেউ যুক্ত করলে কাজ করে। স্বয়ংক্রিয় উত্তরে "🤖 স্বয়ংক্রিয় উত্তর" লেখা থাকে
   - OTP/password চাওয়া মেসেজের উত্তর বট দেয় না, আপনাকে জানায়
   - সীমাবদ্ধতা: এটা নিয়ম মিলিয়ে উত্তর দেয়, মানুষের মতো সব লেখা বোঝে না (বাইরের AI/API নেই)।
     অজানা প্রশ্ন আপনার কাছে আসে; উত্তর দিয়ে "Save as rule" চাপলে পরেরবার নিজে দেবে।
   - Telegram শুধু গত ২৪ ঘণ্টায় যিনি লিখেছেন, সেই private chat-এ উত্তর দিতে দেয়

২) Backup ও নিজে নিজে ঠিক হওয়া
   - ডাটাবেস দুই জায়গায় রাখা হয়: db_backups আর ~/.targs_backup
   - ডাটাবেস নষ্ট বা মুছে গেলে শেষ ভালো backup থেকে নিজে ফিরে আসে
     (একদম খালি থেকে শুরু করতে চাইলে দুই backup ফোল্ডারই মুছুন)
   - দিনে একবার admin-এর Telegram-এ backup যায় (হোস্ট করা project-এর ফাইল এতে থাকে না)
   - বট ৫ মিনিট সাড়া না দিলে নিজে restart হয়; একই বট দুইবার চালু হয় না
   - cloudflared না চললে localhost.run দিয়ে লিংক বানায় (এটাও বাইরের সার্ভিস; লিংক মাঝে মাঝে বদলায়)
   - ফোন restart-এর পর নিজে চালু করতে: F-Droid থেকে Termux:Boot নিন, তারপর
       mkdir -p ~/.termux/boot
       printf '#!/data/data/com.termux/files/usr/bin/sh\ntermux-wake-lock\ncd ~/targs_code_bot && bash start.sh\n' > ~/.termux/boot/targs
       chmod +x ~/.termux/boot/targs

৩) প্রিমিয়াম হোস্টিং
   - ভাষা: Python, Node.js, TypeScript, PHP, Bash, Ruby, Go, C, C++, Java, Rust, Lua, Perl
   - দরকারি টুল (যেটা লাগবে): pkg install nodejs php ruby golang clang openjdk-21 rust lua54 perl
   - npm start, build লাগা website (Vite/React ইত্যাদি), Django, Streamlit, Procfile সমর্থন
   - ২০ MB-র বড় project: কয়েকটা zip করুন; প্রথমটা Upload, বাকিগুলো Files-এ গিয়ে caption ছাড়া পাঠান
   - crash হলে বট ফাইল, লাইন আর কী করতে হবে জানায়

৪) গ্রুপ: গ্রুপে /groupsettings (links, files, welcome)
৫) সমস্যা খুঁজতে: /doctor (কী নেই, কোন ফাইলের কোন লাইনে error)


TARGS CODE v11.0
=================

চালানোর নিয়ম
1) @BotFather -> /revoke দিয়ে নতুন টোকেন নিন (পুরানো টোকেন কোডের ভেতরে লেখা ছিল)।
2) .env.example কপি করে .env বানান, BOT_TOKEN ও ADMIN_IDS দিন।
3) পুরানো targs_code_data.db ফাইল আর hosted_bots ফোল্ডার এই ফোল্ডারে কপি করুন (ইউজার/কয়েন থাকবে)।
   আগে পুরানো বট বন্ধ করুন, আর পুরানো ফোল্ডারের একটা ব্যাকআপ রাখুন।
4) pip install -r requirements.txt
5) python bot.py   (অথবা: bash start.sh)

ফাইল
  bot.py       চালু করার ফাইল
  core.py      config + database
  ui.py        ইমোজি + মেনু + মেসেজ পাঠানো
  hosting.py   হোস্টিং সার্ভার
  features.py  জেনারেট, ফাইল ডেলিভারি, ফোর্স জয়েন, গ্রুপ গার্ড
  handlers.py  কমান্ড ও বাটন
  premium.py   Premium Hosting
  emoji.json   প্রিমিয়াম ইমোজি আইডি

প্রিমিয়াম ইমোজি
  বটের মালিকের (BotFather-এ যে অ্যাকাউন্টে বট) Telegram Premium থাকতে হবে, অথবা বটের
  Fragment username থাকতে হবে। না থাকলে সাধারণ ইমোজি দেখাবে।

হোস্টিং নিরাপত্তা
  Docker না থাকলে হোস্ট করা কোড আপনার সার্ভারের ফাইল (database সহ) পড়তে পারে।
  তাই Approve করার আগে "Download Source" দিয়ে কোড দেখে নিন। অচেনা ইউজারের জন্য
  Docker সহ VPS ব্যবহার করুন।

নতুন কমান্ড: /cancel /paysupport /refund <user_id> <charge_id>

PREMIUM HOSTING
  দাম (শুরুতে): 1 💎 = ৳10 = 24 ঘণ্টা (Basic), Pro x2, Max x3। বট চললেই শুধু কাটে।
  পুরানো সাধারণ কয়েন দিয়ে Premium চলে না।
  অ্যাডমিন: Premium Hosting > Premium Admin > Create Code  ->  auto 5 1 30
            (5 coin, 1 জন ব্যবহার করতে পারবে, 30 দিন মেয়াদ)
  ইউজার: Redeem Code -> Upload Project -> মেইন ফাইল (দরকার হলে নাম্বার) -> Live View
  প্রোগ্রাম কিছু জানতে চাইলে সরাসরি মেসেজ লিখে পাঠান।

  চলে: Python, Node.js, TypeScript (Node 22+), PHP, Bash, Ruby, Go।
  সার্ভারে সেই ভাষা ইনস্টল থাকতে হবে (Termux: pkg install nodejs php ruby golang)।
  চলে না: ওয়েবহুক/ওয়েবসাইট (পাবলিক পোর্ট দরকার), GUI, APK, .exe।

  ডাটা আলাদা রাখা: bwrap বা Docker থাকলে প্রতিটি বট শুধু নিজের ফোল্ডার দেখে, আর সরাসরি চালু হয়।
  না থাকলে (যেমন ফোন/Termux) আলাদা রাখা সম্ভব নয়, তাই সাধারণ ইউজারের কোড
  অ্যাডমিন Approve করার পর চালু হয়। Approve করার আগে কোড দেখে নিন।

v12: সিকিউরিটি, গতি, INPUT
  * Premium-এর প্রজেক্ট ও লাইব্রেরি এখন ~/.targs_premium -এ থাকে (বট shared storage-এ থাকলে),
    তাই ".so is not accessible for the namespace" error হওয়ার কথা নয়। লাইব্রেরি আবার ইনস্টল হবে।
  * হোস্ট করা কোডের বানানো symlink দিয়ে database বা অন্যের ফাইল নামানো যাবে না।
  * সন্দেহজনক কোড (ফোনের storage পড়া, miner, remote shell, লুকানো কোড) অ্যাডমিনকে জানানো হয়।
    এটা antivirus নয়; চালাক malware পার হয়ে যেতে পারে।
  * প্রসেস, RAM, disk, output limit আছে; stop করলে child process-ও বন্ধ হয়।
  * Input: প্রশ্ন এলে শুধু উত্তর লিখে পাঠান (Enter নিজে যায়)। বাটন: Enter, Ctrl+C, Up, Down, Space।
  * ডাটা সেভ এখন একসাথে (0.5 সেকেন্ডে একবার) হয়। হঠাৎ বন্ধ হলে শেষ আধা সেকেন্ডের বদল হারাতে পারে।

  পুরানো ফোল্ডার থেকে আপডেট (Termux):
    1) পুরানো বট বন্ধ করুন (Ctrl+C)
    2) cd ~ && unzip /storage/emulated/0/Download/targs_code_bot_v12.zip
    3) পুরানো ফোল্ডার থেকে .env, targs_code_data.db*, hosted_bots, premium নতুন ফোল্ডারে কপি করুন
    4) cd ~/targs_code_bot && bash start.sh

  জরুরি সীমা: Termux-এ (sandbox নেই) এক ইউজারের চালু প্রোগ্রাম অন্যের ফাইল ও বটের database পড়তে পারে।
  তাই না পড়ে কোনো ইউজারের কোড approve করবেন না। আসল আলাদা রাখার জন্য Linux VPS-এ bwrap বা Docker লাগবে।

v13: WEBSITE / WEB APP LINK
  * Website (index.html) বা web app (Flask, FastAPI, Express, PHP ইত্যাদি) আপলোড করলে
    targs-codex-xxxxxxxx নামে আলাদা লিঙ্ক হয়। Web app-কে env PORT-এ listen করতে হবে।
  * Premium Hosting > Developer Prompt: ইউজার এটা নিজের developer/AI-কে দিয়ে প্রজেক্ট ঠিক করাবে।
  * সাধারণ ইউজারের website অ্যাডমিন approve করার পর চালু হয়।

লিঙ্ক বাইরে থেকে খোলার ব্যবস্থা (Admin: Premium Admin > Web Address)
  ক) নিজের domain + Cloudflare named tunnel (ফোনেও চলে, লিঙ্কে শুধু আপনার domain):
       pkg install cloudflared
       cloudflared tunnel login
       cloudflared tunnel create targs
       cloudflared tunnel route dns targs "*.yourdomain.com"
     ~/.cloudflared/config.yml:
       tunnel: targs
       credentials-file: /data/data/com.termux/files/home/.cloudflared/<ID>.json
       ingress:
         - hostname: "*.yourdomain.com"
           service: http://127.0.0.1:8080
         - service: http_status:404
     চালান: cloudflared tunnel run targs   (আলাদা Termux session-এ)
     বটে পাঠান: domain yourdomain.com
     লিঙ্ক: https://targs-codex-xxxxxxxx.yourdomain.com
  খ) VPS: domain-এর DNS (A record, *.yourdomain.com) VPS-এ দিন, সামনে Caddy বা nginx দিয়ে HTTPS,
     তারপর 127.0.0.1:8080-এ পাঠান। বটে পাঠান: domain yourdomain.com
  গ) শুধু পরীক্ষার জন্য: .env-এ WEB_TUNNEL=1 (লিঙ্কে trycloudflare.com থাকবে, restart-এ বদলায়)।
  কিছু সেট না করলে লিঙ্ক শুধু একই Wi-Fi-তে খোলে।

  সীমা: domain mode-এ প্রতিটি সাইট আলাদা origin। url mode-এ সব সাইট একই origin, তাই এক সাইটের
  JavaScript অন্য সাইটের cookie/storage ব্যবহার করতে পারে; অচেনা ইউজারের জন্য domain mode ব্যবহার করুন।
  ফোন বন্ধ বা Termux বন্ধ থাকলে সব সাইটও বন্ধ থাকে।

v14: DOMAIN ছাড়া লিঙ্ক (VPS)
  দরকার: public IPv4 থাকা Ubuntu 22.04+ / Debian 12+ VPS, port 80 ও 443 খোলা।
    scp targs_code_bot_v14.zip root@SERVER_IP:~      (বা অন্যভাবে ফাইল তুলুন)
    unzip targs_code_bot_v14.zip && cd targs_code_bot
    sudo bash setup_vps.sh
    nano /opt/targs_code_bot/.env        (BOT_TOKEN, ADMIN_IDS)
    systemctl restart targs-bot
  লিঙ্ক: https://SERVER_IP/targs-codex-xxxxxxxx/
  Certificate ৬ দিনের, বট ৩ দিন পরপর নিজে নবায়ন করে। অবস্থা দেখুন: Premium Admin > Web Address।
  সার্ভার নিজের public IP না দেখলে (কিছু cloud-এ) বটে পাঠান: ip SERVER_IP
  ফোনের ডাটা আনতে: targs_code_data.db*, hosted_bots, premium ফোল্ডার /opt/targs_code_bot -এ কপি করে
    sudo chown -R targs:targs /opt/targs_code_bot  তারপর restart। ফোনের বটটি বন্ধ রাখুন।
  সীমা: সব সাইট একই address-এ থাকে, তাই এক সাইটের JavaScript অন্য সাইটের cookie/storage
  ব্যবহার করতে পারে। আলাদা করতে হলে domain mode লাগে। IP বদলালে সব লিঙ্ক বদলায়।
  ফোনে (mobile data/CGNAT) বাইরে থেকে কেউ সরাসরি ঢুকতে পারে না, তাই এই পদ্ধতি ফোনে চলবে না।

v15: VPS / public IP / DOMAIN ছাড়া লিঙ্ক (ফোন থেকেই)
  শুধু চালান: bash start.sh   (Termux-এ cloudflared নিজে ইনস্টল হয়, লিঙ্ক নিজে তৈরি হয়)
  লিঙ্ক: https://<এলোমেলো-শব্দ>.trycloudflare.com/targs-codex-xxxxxxxx/
  সীমা (Cloudflare-এর বিনা-অ্যাকাউন্ট tunnel): শুধু পরীক্ষার জন্য বলা, uptime গ্যারান্টি নেই,
  একসাথে ২০০ request, SSE চলে না। বট/tunnel restart হলে সামনের অংশ বদলায়; বট মালিকদের
  নতুন লিঙ্ক নিজে পাঠায়। targs-codex-xxxxxxxx অংশ একই থাকে।
  ২৪ ঘণ্টা চালাতে: ফোন চার্জে ও internet-এ রাখুন, Android Settings-এ Termux-এর battery
  optimization বন্ধ করুন, Termux swipe করে বন্ধ করবেন না।
  বন্ধ করতে চাইলে .env-এ WEB_TUNNEL=0
