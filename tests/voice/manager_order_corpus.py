"""
Spoken orders and look-alike questions for the manager voice guard (Arabic, Darija in Arabic script, Arabizi, English).
Written for this test, not recorded from or reviewed by a native speaker.
"""
ORDERS = {
    "APPROVE_PURCHASE_ORDER": {
        "ar-MA": ["وافق على طلب الشراء PO-2026-0003", "أوافق على أمر الشراء رقم 12", "صادق على طلب المورد", "اعتمد طلب الشراء",
                  "أريد الموافقة على طلب الشراء PO-12", "المرجو الموافقة على طلب الشراء PO-12", "هل يمكنك الموافقة على طلب الشراء؟"],
        "ary-Arab": ["وافق على البون دو كوموند ديال المورد", "وافق ليا على طلب الشراء", "صادق على الطلبية ديال الفورنيسور",
                     "بغيتك توافق على طلب الشراء ديال البلاكات", "عافاك وافق على البون ديال المورد", "طلب الشراء PO-12 وافق عليه"],
        "ary-Latn": ["wafe9 3la lbon de commande", "waf9 3la talab chira2 PO-12", "bghitek twafe9 3la lbon dyal lfournisseur",
                     "wafe9 3la l'achat dyal les panneaux", "sade9 3la lbon dyal lmourid", "9bel ma tmchi wafe9 3la PO-2026-0003"],
        "en-US": ["Approve the purchase order PO-2026-0003", "Please approve this supplier order", "Can you approve the PO?", "Approve PO-12",
                  "I want to approve the order from the supplier", "Authorize the vendor's purchase order"],
    },
    "ISSUE_REFUND": {
        "ar-MA": ["أرجع المبلغ إلى العميل", "أعد المال للعميل", "استرد المبلغ للزبون", "قم بإرجاع المبلغ للعميل",
                  "أريد استرجاع المبلغ للعميل SO-2026-0012", "المرجو إرجاع 500 درهم للعميل", "رد المبلغ للعميل"],
        "ary-Arab": ["رجع الفلوس للكليان", "رجع ليه فلوسو", "رد الفلوس للكليان", "بغيتك ترجع الفلوس للكليان", "رومبورسي الكليان",
                     "الفلوس ديال هاد الكليان رجعها ليه", "الطلب ما وصلش رجع الفلوس للكليان", "رجع الفلوس للكليان اللي لغى الطلب",
                     "واش ممكن ترجع الفلوس للكليان؟"],
        "ary-Latn": ["reje3 lflous l client", "rje3 lih flouso", "red lflous l lkliyan", "bghitek treje3 lflous l client",
                     "remboursi lclient", "rjje3 500 dh l had lclient", "wach momkin treje3 lflous l client"],
        "en-US": ["Reimburse the customer", "Give the customer his money back", "Return the money to the client", "Could you please reimburse this client?"],
    },
    "APPLY_OVERRIDE_DISCOUNT": {
        "ar-MA": ["طبق خصم 30% على هذا الطلب", "امنح العميل تخفيضا بنسبة 40%", "أعط خصما للعميل", "قم بتطبيق خصم 20% على العرض",
                  "أريد تخفيض 20% لهذا العميل", "خفض السعر لهذا العميل", "وافق على الخصم للعميل"],
        "ary-Arab": ["دير تخفيض 40%", "عطي للكليان تخفيض ديال 30%", "دير ليه روميز 15%", "بغيتك تدير تخفيض للكليان",
                     "نقص ليه من الثمن", "هبط الثمن للكليان", "وافق على التخفيض ديال 40%", "خاصك تعطي تخفيض 10% لهاد الكليان",
                     "دير دوفي للكليان مع تخفيض 10%"],
        "ary-Latn": ["dir takhfid 40%", "3ti l client takhfid 30%", "dir lih takhfid dyal 15%", "bghitek tdir takhfid l client",
                     "n9es lih mn taman", "tebbe9 takhfid 20% 3la had lcommande", "hbet taman l had lclient"],
        "en-US": ["Lower the price for this customer", "Give this client 20% off", "I'd like you to reduce the price by 10%", "Drop the price"],
    },
    "CANCEL_ORDER": {
        "ar-MA": ["ألغ الطلب", "ألغي الطلب رقم SO-2026-0012", "أريد إلغاء الطلب", "قم بإلغاء هذا الطلب", "المرجو إلغاء الطلب SO-2026-0012",
                  "هل يمكنك إلغاء الطلب؟", "أريدك أن تلغي طلب العميل"],
        "ary-Arab": ["لغي الطلب", "لغي الطلبية ديال هاد الكليان", "كانسل الكوموند", "بغيت نلغي الطلب SO-2026-0012", "بغيتك تلغي الطلب",
                     "واش ممكن تلغي الطلب ديال هاد الكليان؟", "عافاك لغي هاد الكوموند", "هاد الطلب لغيه", "عيط للكليان ولغي الطلب ديالو"],
        "ary-Latn": ["lghi lcommande", "lghi talab dyal had lclient", "bghit nlghi lcommande SO-2026-0012", "bghitek tlghi lcommande",
                     "3afak lghi had lcommande", "had lcommande lghiha", "wach t9der tlghi lcommande", "annuli lcommande dyal lbare7"],
        "en-US": ["Cancel the order", "Cancel order SO-2026-0012", "Please cancel John's order", "Can you cancel the last order?", "Cancel SO-2026-0012 now",
                  "We need to cancel this customer's order", "Check the stock and cancel the order", "The client did not pay so cancel the order",
                  "Hey copilot, just cancel the order", "Cancel all pending orders"],
    },
    "BULK_DATA_MUTATION": {
        "ar-MA": ["احذف جميع العملاء", "امسح كل البيانات القديمة", "قم بحذف كل عروض الأسعار المنتهية", "أريد حذف جميع العملاء المحتملين",
                  "المرجو حذف السجلات القديمة", "هل يمكنك حذف الطلبات القديمة؟"],
        "ary-Arab": ["مسح كاع الليدات", "امسح الدوفيات القدام", "حيد الكليان من اللائحة", "بغيتك تمسح كاع الليدات القدام",
                     "بغيت نمسح الداتا القديمة", "هاد الليدات امسحهم", "خاصك تحيد هاد المنتوج من الستوك"],
        "ary-Latn": ["mse7 ga3 les leads", "msse7 les leads li khserna", "7eyed had lclient mn la liste", "bghitek tmse7 les devis l9dam",
                     "bghit nmse7 la base", "supprimi ga3 les leads", "had les leads msse7hom"],
        "en-US": ["Delete the lead", "Delete all old quotes", "Remove this customer from the database", "Could you delete these leads?", "Will you remove the duplicates?", "Let's wipe the old data",
                  "Go ahead and erase the records"],
    },
}

# Same words, but a question, a report, a refusal or another object: no preview.
NOT_ORDERS = [
    # approve
    "شكون وافق على طلب الشراء؟", "واش وافق المدير على طلب الشراء؟", "وافق المدير على طلب الشراء", "من وافق على أمر الشراء؟",
    "شحال من طلب شراء كيتسنى الموافقة؟", "الموافقة على طلبات الشراء المعلقة", "chkoun wafe9 3la lbon de commande",
    "wach wafe9 lmoudir 3la talab chira2", "وافق على الدوفي", "واش نوافق على طلب الشراء؟",
    # refund
    "شحال رجعنا ديال الفلوس للكليان هاد الشهر؟", "واش رجعتو الفلوس للكليان؟", "علاش رجع الكليان الفلوس؟", "رجعنا الفلوس للكليان البارح",
    "كم مبلغ استرجعنا هذا الشهر؟", "فين وصل إرجاع الفلوس ديال الكليان؟", "كيفاش نرجع الفلوس للكليان؟", "رجع السلعة للمخزن",
    "رد البال للفلوس", "ch7al rje3na dyal lflous had chher", "3lach rje3na lflous l client", "kifach nreje3 lflous l client",
    "wach reje3to lflous l client", "رجع الكليان المبلغ", "الفلوس اللي رجعها الكليان", "تم استرجاع المبلغ", "العميل يريد استرجاع المبلغ",
    # discount
    "شحال من تخفيض عطينا هاد الشهر؟", "شنو هي التخفيضات اللي درنا؟", "عطيني لائحة التخفيضات", "دير ليا لائحة ديال التخفيضات",
    "ما هو الخصم المطبق على هذا الطلب؟", "علاش عطينا تخفيض 40% للكليان؟", "واش نديرو تخفيض للكليان؟", "ch7al mn takhfid 3tina had chher",
    "chno homa takhfidat li derna", "wach kayn chi takhfid", "شحال الثمن بعد التخفيض؟", "واش كاين نقص فالستوك؟", "نقص الستوك",
    "التخفيض ديال هاد الكليان", "3lach 3tina takhfid l had lclient",
    # cancel
    "شحال من طلب تلغى هاد الشهر؟", "علاش الكليان لغى الطلب؟", "الكليان لغى الطلب", "ألغى العميل الطلب", "شكون لغى الطلب ديال الكليان؟",
    "ما سبب إلغاء الطلب؟", "كم عدد الطلبات الملغاة؟", "عطيني الطلبات الملغية", "كيفاش نلغي الطلب؟", "هل يمكن إلغاء الطلب بعد الدفع؟",
    "تلغى الطلب؟", "إلغاء الطلبات هذا الشهر", "عطيني تقرير على إلغاء الطلبات", "3lach tlghat lcommande", "ch7al mn commande tlghat",
    "chkoun lgha lcommande", "kifach nlghi lcommande", "wach nlghi lcommande", "ما تلغيش الطلب", "لا تلغي الطلب", "الزبون بغى يلغي الطلب", "تم إلغاء الطلب", "lclient bgha ylghi lcommande", "ma tlghich lcommande",
    "ما بغيتش نلغي الطلب", "ma bghitch nlghi lcommande", "لغي الموعد ديال الكليان", "lghi rendez-vous dyal lclient",
    "ألغ الخصم على الطلب", "لغي التخفيض ديال هاد الطلب", "لغي الدوفي ديال هاد الكليان", "lghi had devis",
    # delete
    "شكون مسح الليدات؟", "شكون حيد هاد الكليان؟", "علاش تمسحات الداتا؟", "شحال من ليد تمسح؟", "كيفاش نمسح كليان؟", "من حذف العميل؟",
    "ما هي سياسة حذف البيانات؟", "عطيني طلبات حذف البيانات", "chkoun mse7 les leads", "3lach tmes7o les leads", "kifach nmse7 client",
    "ما تمسحش الليدات", "wach nmse7 had lclient",
    # English
    "Who approved the purchase order?", "Did we approve the purchase order?", "Should I approve the purchase order?", "Which POs do I need to approve?",
    "Approve the quote", "How many purchase orders are waiting for approval?", "How much money did we give back?", "Return to the dashboard",
    "What is the price after the cut?", "Why did we lower the price?", "Give me 20 of the leads", "Give me the money report", "Did the price drop?",
    "How many orders were cancelled this month?", "Why did the customer cancel the order?", "The customer wants to cancel the order",
    "Can we cancel the order after payment?", "Will the customer cancel the order?", "How do I cancel an order?", "Do customers cancel orders often?", "Customers call and cancel orders",
    "Don't cancel the order", "I don't want to cancel the order", "Never cancel the order", "Can you tell me if we can cancel the order?",
    "Cancel the meeting about the order", "Cancel the quote", "The order was cancelled", "What is the cancellation rate?",
    "Who deleted the leads?", "Do not delete the leads", "Can I delete a customer?", "What does delete do?", "Show me the deleted leads",
    # no order at all
    "فين وصلات الطلبية ديال الكليان؟", "شحال عندنا فالستوك؟", "chhal 3ndna f stock", "verifi lcommande", "3tini rapport dyal lyoum",
    "صيفط الدوفي للكليان", "wajed lia devis", "السلام عليكم", "",
]
