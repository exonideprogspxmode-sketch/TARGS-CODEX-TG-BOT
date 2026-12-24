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
