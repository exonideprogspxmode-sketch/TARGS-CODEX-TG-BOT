লিংক নিয়ে সমস্যা হলে
  বটে admin থেকে /links দিন, অথবা terminal-এর "LINKS" অংশ দেখুন।
  প্রতিটা পদ্ধতি চলছে কি না এবং না চললে কেন, সেখানে লেখা থাকে।
  দরকারি program:  pkg install cloudflared openssh proot
  ✅ মানে ফোন থেকে পাঠানো পরীক্ষার অনুরোধ লিংক হয়ে বটে পৌঁছেছে।
  srv.us-এর লিংক account ছাড়াই restart-এও একই থাকে (~/.targs_code/ssh_link_key ফাইলটা যতদিন থাকে)।
  Serveo, tunnl.gg, Pinggy-র ফ্রি লিংকে visitor আগে একটা সতর্কতা পাতা দেখে। এটা সেই সার্ভিসের নিয়ম।

পুরনো বটে নতুন কোড বসাতে
  python targs_update.py
  (.env, database ও আপলোড করা ফাইল যেমন আছে তেমন থাকে; পুরনো কোড old_code_... folder-এ রাখা হয়)

TARGS CODE v21 - ওয়েবসাইটের স্থায়ী লিংক, একাধিক backup লিংক, খোলা rules-এও Firebase backup
====================================================================

স্থায়ী লিংক চালু করা (একবার করলেই হবে, ডোমেইন লাগে না)
   ১) cloudflare.com-এ ফ্রি account খুলুন
   ২) Dashboard-এ "Workers & Pages" একবার খুলুন (আপনার workers.dev নাম তৈরি হবে)
   ৩) My Profile > API Tokens > Create Token > "Edit Cloudflare Workers"
   ৪) .env-এ লিখুন:  CF_API_TOKEN=আপনার-token      তারপর বট restart করুন
   প্রতিটা ওয়েবসাইট পাবে: https://targs-codex-xxxxxxxx.<আপনার নাম>.workers.dev
   restart করলেও ঠিকানা একই থাকে। বট বা project বন্ধ থাকলে "offline" পাতা দেখায়।
   ফ্রি সীমা: ১০০টা Worker, দিনে ১,০০,০০০ request। token কাউকে দেবেন না।
   অন্যের আপলোড করা ওয়েবসাইট আপনার Cloudflare account থেকে চলবে, তাই দেখে approve করুন।

লিংক (একসাথে চলে, একটা বন্ধ হলে অন্যটা থাকে)
   pkg install cloudflared openssh
   Cloudflare (trycloudflare), localhost.run, Pinggy, Serveo
   এগুলোর ঠিকানা restart-এ (Pinggy প্রায় ১ ঘণ্টা পর পর) বদলায়; স্থায়ী লিংক সেগুলো অনুসরণ করে।
   ssh সেবাগুলো অন্য কোম্পানির, তারা traffic দেখতে পারে। বন্ধ করতে: WEB_TUNNEL_BACKUP=0
   কোন লিংক কী অবস্থায়: Premium Admin > Web Address

"localhost"-এ চলা প্রোগ্রাম
   বট PORT env দেয়, প্রোগ্রামের লেখা বা code থেকে port খুঁজে নেয়, 127.0.0.1 ও ::1 দুটোই দেখে।
   সব রকম প্রোগ্রাম চলবে এমন নিশ্চয়তা নেই: ফোনে যে runtime বা library নেই, সেটা চলবে না।

Firebase
   google-services.json main.py-এর পাশে রাখলেই (বা .env-এ FIREBASE_URL) backup চালু হয়।
   rules খোলা (true) থাকলে: শুধু encrypted backup (targs_sealed)। কেউ পড়তে বা নকল করতে পারবে না,
     তবে মুছে দিতে পারবে। Console থেকে control বা পড়ার মতো তালিকা নেই।
   rules false + firebase-key.json থাকলে: আগের মতো সব (তালিকা, console control, backup)।
   backup-এর চাবি BOT_TOKEN থেকে তৈরি। token বদলালে পুরনো backup খুলবে না; চাইলে VAULT_SECRET দিন
     এবং সেটা আলাদা জায়গায় লিখে রাখুন।
   যা backup হয় না: হোস্ট করা বটের token, variable, code ও auto-reply চ্যাট। এগুলোর কপি নিজে রাখুন।

মেনু
   tree-লাইন এখন একটানা থাকে, ফাঁকা লাইনে কাটে না, লম্বা লাইন পাশে সুন্দরভাবে ভাঙে।

আপডেট: নতুন ফোল্ডারে খুলে .env, targs_code_data.db, hosted_bots, premium, db_backups,
   google-services.json, firebase-key.json (যেটা আছে) কপি করে bash start.sh

(নিচে v20-এর নোট; Firebase ও লিংক নিয়ে উপরের লেখাটাই ঠিক)


TARGS CODE v20 - নতুন structure, Orders প্যানেল, Firebase backup/restore
====================================================================

চালু করা
   bash start.sh      (অথবা: python main.py)

পুরনো ফোল্ডার থেকে আসলে
   ১) পুরনো বট বন্ধ করুন, আর পুরনো ফোল্ডারের একটা কপি রাখুন
   ২) এই zip নতুন ফোল্ডারে খুলুন
   ৩) পুরনো ফোল্ডার থেকে কপি করুন: .env, targs_code_data.db, hosted_bots, premium, db_backups,
      firebase-key.json (যেটা যেটা আছে)
   ৪) bash start.sh

ফাইল
   main.py                  চালু করার ফাইল (আগে bot.py)
   targs/command_center.py  মেনু, বাটন, command (আগে handlers.py + features.py)
   targs/hosting_engine.py  Hosting ও Premium Hosting (আগে hosting.py + premium.py)
   targs/order_desk.py      payment, কেনাকাটা, admin Orders (নতুন)
   targs/cloud_vault.py     Firebase backup ও restore
   targs/care_center.py     auto reply, doctor, backup (আগে assistant.py)
   targs/database.py        ডাটাবেস ও settings (আগে core.py)
   targs/interface.py       বাটন, tree-style লেখা (আগে ui.py)
   targs/live_console.py    সবুজ tree-style terminal (নতুন)
   assets/emoji.json

Orders (Admin Panel > Orders & Buyers, বা /orders)
   Waiting / Approved / Rejected list, Approve, Reject, Re-open, Reverse
   All Buyers: কে কী কিনেছে, phone, coin, VIP; সেখান থেকে coin, VIP, message, ban
   Search: /order TrxID (বা request নম্বর, user ID, @username)
   Check Stars: Telegram-এ এসেছে কিন্তু বটে যোগ হয়নি এমন Stars payment
   Coin দিয়ে hosting plan এখন request হয়ে আসে; Approve করলে coin কাটে ও সময় যোগ হয়

Request হারায় না
   আগে database-এ লেখা হয়, তারপর admin-কে পাঠানো হয়। না পৌঁছালে ১০ মিনিট পর পর আবার যায়।
   বট restart হলেও বেছে নেওয়া amount মনে থাকে। ভুল ADMIN_IDS থাকলে terminal-এ সতর্ক করে।
   সব admin ID-ই ভুল হলে কাউকে পাঠানো যায় না; .env ঠিক করলে জমে থাকা request চলে আসবে।

Firebase backup ও restore
   targs/vault-এ user, coin, VIP, কেনাকাটা, payment, ফাইলের তালিকা, settings জমা হয়।
   নতুন বা খালি database নিয়ে চালু হলে বট আগে সেখান থেকে ফিরিয়ে আনে, তারপর কিছু আপলোড করে।
   হাতে করতে: /firebase > Restore from Firebase
   যা জমা হয় না: হোস্ট করা বটের token, variable, code ও চালু অবস্থা, auto-reply-র চ্যাট।
   ফোন নষ্ট হলে হোস্ট করা project আবার আপলোড করতে হবে।
   একটা Firebase database শুধু একটা বট ব্যবহার করবে।
   Console থেকে approve: targs/admin/commands/c1 = {"action": "approve", "order": 12}  (বা "reject")


TARGS CODE v19 - Firebase, ফোন verification, কম ফাইল
====================================================

আগে এটা করুন (জরুরি)
   Firebase console > Realtime Database > Rules:
       {"rules": {".read": false, ".write": false}}
   তারপর Publish। rules true থাকলে যে কেউ সব ডাটা পড়তে ও মুছতে পারে,
   তাই বট খোলা ডাটাবেজে কিছু পাঠায় না।
   (আপনার Android app যদি এই ডাটাবেজ সরাসরি ব্যবহার করে, lock করলে app-এর ওই অংশ বন্ধ হবে।
    তখন আলাদা rules লাগবে।)

Firebase চালু করা
   ১) Firebase console > Project settings > Service accounts > Generate new private key
   ২) ফাইলের নাম firebase-key.json দিয়ে বটের ফোল্ডারে রাখুন
   ৩) .env-এ FIREBASE_URL=https://targs-codex-default-rtdb.firebaseio.com
   ৪) বট restart করে /firebase লিখুন
   এই key কাউকে দেবেন না। হোস্ট করা code approve করার আগে পড়ে নিন, কারণ Termux-এ sandbox নেই।

ডাটা কোথায় থাকে (targs-এর নিচে)
   users, payments, buyers, tickets, stats, status, vault : বট লেখে
   admin/control  : সেটিংস, console থেকে বদলালে বটে চলে আসে
       maintenance, force_join (true/false)   welcome (লেখা)
       daily_bonus, refer_bonus, shop_coin_rate (সংখ্যা)
       phone_verify (off / optional / required)   bkash, nagad (নম্বর বা off)
   admin/commands : একবার চালানোর নির্দেশ, যেমন commands/c1 =
       {"action": "add_coins", "user": 123456789, "amount": 50}
       action: add_coins, add_premium_coins, ban, unban, message (text), broadcast (text),
               approve, reject (order = request নম্বর)
       চালানোর পর সেখানেই status ও result লেখা হয়
   আপলোড হয় না: হোস্ট করা বটের token, variable, code, auto-reply-র চ্যাট

ফোন verification
   Admin Panel > Phone Verify (off > optional > required)। শুরুতে off।
   Telegram-এর "Share my number" বাটন দিয়ে, SMS বা খরচ নেই। ইউজার: /verify, /removephone

TARGS CODE v18 - নতুন ফিচার
===========================

১) bKash / Nagad payment
   - Admin Panel > Payments (বা নিচের কীবোর্ডে "💳 Payments") থেকে নিজের নম্বর দিন
   - ইউজার: 💳 Add Money > টাকা > নম্বরে Send Money > TrxID পাঠায়
   - আপনার কাছে Approve / Reject বাটনসহ মেসেজ আসে। Approve করলে coin যোগ হয়
   - বট টাকা যাচাই করতে পারে না। Approve করার আগে নিজের bKash/Nagad app-এ TrxID ও টাকা মিলিয়ে নিন
   - Shop Coin-ও বিক্রি করতে চাইলে "Set Shop Coin Rate"-এ ৳1 = কত coin দিন (0 = বন্ধ)
২) Support ticket-এ "↩ Reply" চেপে সরাসরি উত্তর (লেখা বা ছবি)
৩) 🆕 New Files / Popular, আর যে চায় তার জন্য নতুন ফাইলের notification
৪) Daily Bonus streak: টানা নিলে প্রতিদিন ১০% করে বাড়ে, সর্বোচ্চ ৬০% (বন্ধ: DAILY_STREAK=0)
৫) 📘 Guide (বাংলা) আর 📦 Sample Bot
৬) প্রতিদিন রাত ৯টার পর admin-এর কাছে রিপোর্ট; যেকোনো সময় /report


TARGS CODE v17 - ঠিক করা সমস্যা
===============================

Force Join চালু করার নিয়ম (জরুরি)
   - বটকে প্রতিটা চ্যানেলে ADMIN করুন, আর "Invite Users via Link" অনুমতি দিন
   - Admin Panel > Add Channel: @username পাঠান, অথবা চ্যানেলের যেকোনো পোস্ট forward করুন
   - যোগ করার পর "Channel List" খুলে প্রতিটার পাশে সমস্যা আছে কি না দেখুন
   - আগে যোগ করা চ্যানেল একবার Remove করে আবার Add করলে ভালো হয়
   - বট admin হওয়ার আগে পাঠানো join request বট দেখতে পায় না। ইউজারকে request বাতিল করে আবার পাঠাতে হবে
   - চ্যানেলে সমস্যা থাকলে ইউজার আটকে যায় না, admin মেসেজ পায়।
     আটকে রাখতে চাইলে .env-এ FORCE_JOIN_STRICT=1 দিন

যা ঠিক হলো
   - join করা বা request পাঠানো চ্যানেল আর দেখায় না, Verify একই মেসেজ আপডেট করে
   - নতুন code অনুমোদনের আগে Stop/Restart দিয়ে চালানো যেত, এখন যায় না
   - একসাথে কয়েকটা ফাইল পাঠালে আর মিশে যায় না
   - Variables বদলালে admin অনুমোদনের অনুরোধ পায়
   - ছবি/ফাইল পাঠালে উত্তর পায়; Support-এ screenshot পাঠানো যায়
   - progress bar-কে আর প্রশ্ন ভাবে না
   - Stars payment: আগে coin যোগ, তারপর রসিদ একসাথে সেভ; banned ইউজার কিনতে পারে না
   - Help, VIP-এর বাকি দিন, group-এর rate limit নোটিশ, আর লেখাগুলো সাজানো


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
5) python main.py   (অথবা: bash start.sh)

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
