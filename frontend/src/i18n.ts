export type AppLanguage = 'en' | 'hi';

export interface Translations {
  nav: {
    home: string;
    journey: string;
    alerts: string;
    settings: string;
    railOps: string;
    corridor: string;
    noActiveRoute: string;
    readyForSetup: string;
    timetable: string;
    dismiss: string;
    close: string;
  };
  home: {
    badge: string;
    subtitle: string;
    headline: string;
    routeAndTrains: string;
    connecting: string;
    singleTrain: string;
    originStation: string;
    originPlaceholder: string;
    destStation: string;
    destPlaceholder: string;
    train1No: string;
    trainPlaceholder: string;
    serviceDate: string;
    transferJunction: string;
    junctionPlaceholder: string;
    train2No: string;
    train2Placeholder: string;
    startJourney: string;
    startingJourney: string;
    preBookingCheck: string;
    emptyTitle: string;
    emptyDesc: string;
    readyNote: string;
    survivalRate: string;
    arrival: string;
    walk: string;
    buffer: string;
    fogAvg: string;
    direct: string;
    errIncomplete: string;
    errSameStn: string;
    errDistinctStn: string;
  };
  journey: {
    noActive: string;
    planTitle: string;
    planDesc: string;
    planCta: string;
    liveCockpit: string;
    recoveringBadge: string;
    connectionAtRisk: string;
    acknowledge: string;
    saving: string;
    planBShort: string;
    survivalProb: string;
    connectionMargin: string;
    estArr: string;
    dep: string;
    arrivalTarget: string;
    transferWalk: string;
    netBuffer: string;
    done: string;
    active: string;
    train: string;
    onSchedule: string;
    delaySuffix: string;
    awaitingTelemetry: string;
    stationAssist: string;
    stationAssistDesc: string;
    planB: string;
    planBDesc: string;
    journeyCircle: string;
    journeyCircleDesc: string;
    offlineCard: string;
    offlineCardDesc: string;
    savedPrefix: string;
  };
  alerts: {
    title: string;
    subtitle: string;
    all: string;
    active: string;
    allClear: string;
    emptyDesc: string;
  };
  settings: {
    title: string;
    subtitle: string;
    languageTitle: string;
    powerTitle: string;
    batteryTitle: string;
    batteryDesc: string;
    gpsTitle: string;
    gpsDesc: string;
    notificationsTitle: string;
    highRiskAlertsLabel: string;
    savedBanner: string;
  };
  planB: {
    eyebrow: string;
    title: string;
    note: string;
    redirectReady: string;
    continueIrctc: string;
    loading: string;
    empty: string;
    recommended: string;
    feasibility: string;
    buffer: string;
    seats: string;
    duration: string;
    fareEst: string;
    iveBooked: string;
    confirming: string;
    confirmedPrefix: string;
  };
  station: {
    eyebrow: string;
    titlePrefix: string;
    fromPlatform: string;
    toPlatform: string;
    stepFree: string;
    concourseHeading: string;
    calculating: string;
    distance: string;
    estWalk: string;
    pace: string;
    access: string;
    stepFreeVal: string;
    stairsVal: string;
    turnByTurn: string;
  };
  circle: {
    eyebrow: string;
    title: string;
    generating: string;
    tempLink: string;
    copyLink: string;
    copied: string;
    expiresPrefix: string;
    privacyNote: string;
    publicView: string;
    connectionSurvival: string;
    routeLegs: string;
    error: string;
  };
  offline: {
    eyebrow: string;
    title: string;
    empty: string;
    offlinePrefix: string;
    lastKnown: string;
    disclaimer: string;
    cachedJourney: string;
    lastKnownSurvival: string;
    projectedBuffer: string;
    savedLegs: string;
    cachedTopPlanB: string;
  };
}

const EN: Translations = {
  nav: {
    home: 'Home',
    journey: 'My Journey',
    alerts: 'Alerts',
    settings: 'Settings',
    railOps: 'RAIL OPS',
    corridor: 'CORRIDOR',
    noActiveRoute: 'No active route',
    readyForSetup: 'Ready for setup',
    timetable: 'TIMETABLE',
    dismiss: 'Dismiss',
    close: 'Close',
  },
  home: {
    badge: 'PRE-DEPARTURE INTELLIGENCE',
    subtitle: 'Indian Railways · Winter Fog Watch',
    headline: 'Protect your railway connection before you board.',
    routeAndTrains: 'Route & Trains',
    connecting: 'Connecting',
    singleTrain: 'Single Train',
    originStation: 'Origin Station',
    originPlaceholder: 'Enter code (e.g. SC)',
    destStation: 'Destination Station',
    destPlaceholder: 'Enter code (e.g. VSKP)',
    train1No: 'Train 1 No.',
    trainPlaceholder: 'Train number',
    serviceDate: 'Service Date',
    transferJunction: 'Transfer Junction',
    junctionPlaceholder: 'Junction code (e.g. BZA)',
    train2No: 'Connecting Train 2 No.',
    train2Placeholder: 'Train 2 number',
    startJourney: 'Start Journey',
    startingJourney: 'Starting Journey...',
    preBookingCheck: 'PRE-BOOKING RISK CHECK',
    emptyTitle: 'Enter your route to evaluate survival probability',
    emptyDesc:
      'Provide origin, destination, train numbers, and service date to inspect fog delay margins before boarding.',
    readyNote: 'Ready for single-train or 2-leg connecting timetables.',
    survivalRate: 'SURVIVAL RATE',
    arrival: 'Arrival',
    walk: 'Walk',
    buffer: 'Buffer',
    fogAvg: 'Fog Avg',
    direct: 'Direct',
    errIncomplete: 'Complete all required route and train fields first.',
    errSameStn: 'Origin and destination stations must differ.',
    errDistinctStn: 'Origin, transfer hub, and destination must be distinct.',
  },
  journey: {
    noActive: 'NO ACTIVE JOURNEY',
    planTitle: 'Plan a train or connection to begin tracking',
    planDesc:
      'Enter your train numbers and stations on the Home planner to monitor delays, weather risk, and transfer buffers.',
    planCta: 'Plan Journey on Home',
    liveCockpit: 'Live Cockpit',
    recoveringBadge: 'RECOVERING · PLAN B BOOKED',
    connectionAtRisk: 'Connection at risk',
    acknowledge: 'Acknowledge',
    saving: 'Saving...',
    planBShort: 'Plan B →',
    survivalProb: 'SURVIVAL PROBABILITY',
    connectionMargin: 'Connection Margin',
    estArr: 'Est. Arr',
    dep: 'Dep',
    arrivalTarget: 'Arrival Target',
    transferWalk: 'Transfer Walk',
    netBuffer: 'Net Buffer',
    done: 'Done',
    active: 'Active',
    train: 'Train',
    onSchedule: 'On schedule',
    delaySuffix: 'm delay',
    awaitingTelemetry: 'Awaiting telemetry',
    stationAssist: 'Station Assist',
    stationAssistDesc: 'indoor platforms & step-free pathfinding',
    planB: 'Plan B',
    planBDesc: 'Alternate trains & external IRCTC booking',
    journeyCircle: 'Journey Circle',
    journeyCircleDesc: 'Login-free live status link for family',
    offlineCard: 'Offline Card',
    offlineCardDesc: 'Device snapshot',
    savedPrefix: 'Saved',
  },
  alerts: {
    title: 'Alert Center',
    subtitle: 'Connection advisories, platform changes, and escalations',
    all: 'All',
    active: 'Active',
    allClear: 'ALL CLEAR',
    emptyDesc:
      'No alerts match this view. Delay and platform advisories will appear here automatically.',
  },
  settings: {
    title: 'Settings & Preferences',
    subtitle: 'Language, battery efficiency, GPS consent, and alert rules.',
    languageTitle: 'Language',
    powerTitle: 'Power & Telemetry',
    batteryTitle: 'Battery Saver Mode',
    batteryDesc: 'Switches live cockpit refresh to 15s cadence on overnight runs.',
    gpsTitle: 'Foreground GPS Consent',
    gpsDesc: 'Refines speed and station proximity only while the app is open.',
    notificationsTitle: 'Notifications',
    highRiskAlertsLabel: 'High-Risk Connection Alerts (< 60%)',
    savedBanner: 'Preferences saved.',
  },
  planB: {
    eyebrow: 'IRCTC EXTERNAL CHECKOUT',
    title: 'Plan B Recovery',
    note: 'Both your original train and backup option remain tracked until you confirm booking after external IRCTC checkout.',
    redirectReady: 'External IRCTC search prepared:',
    continueIrctc: 'Continue to IRCTC ↗',
    loading: 'Loading ranked alternatives...',
    empty: 'No feasible backup options available yet.',
    recommended: 'RECOMMENDED',
    feasibility: 'Feasibility',
    buffer: 'Buffer',
    seats: 'Seats',
    duration: 'Duration',
    fareEst: 'Fare Est.',
    iveBooked: "I've Booked",
    confirming: 'Confirming...',
    confirmedPrefix: 'CONFIRMED ·',
  },
  station: {
    eyebrow: 'INDOOR STATION MAP',
    titlePrefix: 'Station Assist',
    fromPlatform: 'From Platform',
    toPlatform: 'To Platform',
    stepFree: 'Step-Free (Lifts / Ramps)',
    concourseHeading: 'CONCOURSE & PLATFORMS',
    calculating: 'Calculating shortest route...',
    distance: 'Distance',
    estWalk: 'Est. Walk',
    pace: 'Pace',
    access: 'Access',
    stepFreeVal: 'Step-Free',
    stairsVal: 'Stairs',
    turnByTurn: 'Turn-by-Turn Route',
  },
  circle: {
    eyebrow: 'LOGIN-FREE FAMILY VIEW',
    title: 'Journey Circle Share',
    generating: 'Generating temporary share token...',
    tempLink: 'TEMPORARY SHARE LINK',
    copyLink: 'Copy Link',
    copied: 'Copied',
    expiresPrefix: 'Expires',
    privacyNote: 'PNR, coach, seat, and private session identifiers are stripped.',
    publicView: 'PUBLIC FAMILY VIEW',
    connectionSurvival: 'Connection Survival',
    routeLegs: 'Route Legs',
    error: 'Could not generate share link.',
  },
  offline: {
    eyebrow: 'LOCAL DEVICE CACHE',
    title: 'Offline Journey Card',
    empty:
      'No cached snapshot stored yet. Load an active journey while online to keep an offline backup card.',
    offlinePrefix: 'Offline Mode — ',
    lastKnown: 'Last Known Snapshot',
    disclaimer:
      'Saved to device storage. Times below reflect the last synced state and are not live when disconnected.',
    cachedJourney: 'CACHED JOURNEY',
    lastKnownSurvival: 'Last Known Survival',
    projectedBuffer: 'Projected Buffer',
    savedLegs: 'SAVED LEGS',
    cachedTopPlanB: 'CACHED TOP PLAN B',
  },
};

const HI: Translations = {
  nav: {
    home: 'होम',
    journey: 'मेरी यात्रा',
    alerts: 'अलर्ट',
    settings: 'सेटिंग्स',
    railOps: 'रेल संचालन',
    corridor: 'रूट कॉरिडोर',
    noActiveRoute: 'कोई सक्रिय रूट नहीं',
    readyForSetup: 'सेटअप के लिए तैयार',
    timetable: 'समय-सारणी',
    dismiss: 'बंद करें',
    close: 'बंद करें',
  },
  home: {
    badge: 'प्रस्थान-पूर्व जोखिम जांच',
    subtitle: 'भारतीय रेलवे · शीतकालीन कोहरा निगरानी',
    headline: 'बोर्डिंग से पहले अपने ट्रेन कनेक्शन की सुरक्षा जांचें।',
    routeAndTrains: 'रूट और ट्रेनें',
    connecting: 'कनेक्टिंग ट्रेन',
    singleTrain: 'एकल ट्रेन',
    originStation: 'प्रारंभिक स्टेशन',
    originPlaceholder: 'स्टेशन कोड दर्ज करें (जैसे SC)',
    destStation: 'गंतव्य स्टेशन',
    destPlaceholder: 'गंतव्य कोड दर्ज करें (जैसे VSKP)',
    train1No: 'ट्रेन 1 नंबर',
    trainPlaceholder: 'ट्रेन नंबर',
    serviceDate: 'यात्रा तिथि',
    transferJunction: 'ट्रांसफर जंक्शन',
    junctionPlaceholder: 'जंक्शन कोड (जैसे BZA)',
    train2No: 'कनेक्टिंग ट्रेन 2 नंबर',
    train2Placeholder: 'दूसरी ट्रेन का नंबर',
    startJourney: 'यात्रा शुरू करें',
    startingJourney: 'यात्रा शुरू हो रही है...',
    preBookingCheck: 'बुकिंग-पूर्व जोखिम आकलन',
    emptyTitle: 'कनेक्शन बचने की संभावना देखने के लिए रूट दर्ज करें',
    emptyDesc:
      'कोहरे की देरी और ट्रांसफर बफर जांचने के लिए स्टेशन, ट्रेन नंबर और तारीख भरें।',
    readyNote: 'एकल या दो-ट्रेन कनेक्शन समय-सारणी के लिए तैयार।',
    survivalRate: 'कनेक्शन बचने की संभावना',
    arrival: 'आगमन',
    walk: 'पैदल समय',
    buffer: 'बफर',
    fogAvg: 'कोहरा औसत',
    direct: 'सीधी ट्रेन',
    errIncomplete: 'कृपया पहले सभी आवश्यक स्टेशन और ट्रेन विवरण भरें।',
    errSameStn: 'प्रारंभिक और गंतव्य स्टेशन अलग होने चाहिए।',
    errDistinctStn: 'प्रारंभिक, जंक्शन और गंतव्य स्टेशन अलग होने चाहिए।',
  },
  journey: {
    noActive: 'कोई सक्रिय यात्रा नहीं',
    planTitle: 'ट्रैकिंग शुरू करने के लिए ट्रेन या कनेक्शन सेट करें',
    planDesc:
      'देरी, मौसम जोखिम और ट्रांसफर बफर देखने के लिए होम पेज पर अपनी ट्रेन का विवरण दर्ज करें।',
    planCta: 'होम पर यात्रा सेट करें',
    liveCockpit: 'लाइव कॉकपिट',
    recoveringBadge: 'रिकवरिंग · प्लान B बुक',
    connectionAtRisk: 'कनेक्शन जोखिम में है',
    acknowledge: 'स्वीकार करें',
    saving: 'सहेजा जा रहा है...',
    planBShort: 'प्लान B →',
    survivalProb: 'कनेक्शन बचने की संभावना',
    connectionMargin: 'कनेक्शन मार्जिन',
    estArr: 'अनुमानित आगमन',
    dep: 'प्रस्थान',
    arrivalTarget: 'गंतव्य समय',
    transferWalk: 'प्लेटफॉर्म पैदल',
    netBuffer: 'शुद्ध बफर',
    done: 'पूर्ण',
    active: 'सक्रिय',
    train: 'ट्रेन',
    onSchedule: 'समय पर',
    delaySuffix: 'मिनट देरी',
    awaitingTelemetry: 'डेटा की प्रतीक्षा',
    stationAssist: 'स्टेशन सहायता',
    stationAssistDesc: 'प्लेटफॉर्म नक्शा और स्टेप-फ्री मार्ग',
    planB: 'प्लान B',
    planBDesc: 'वैकल्पिक ट्रेनें और IRCTC बुकिंग',
    journeyCircle: 'यात्रा सर्कल',
    journeyCircleDesc: 'परिवार के लिए लाइव स्टेटस लिंक',
    offlineCard: 'ऑफलाइन कार्ड',
    offlineCardDesc: 'डिवाइस में सहेजा गया डेटा',
    savedPrefix: 'सहेजा गया',
  },
  alerts: {
    title: 'अलर्ट केंद्र',
    subtitle: 'कनेक्शन चेतावनी, प्लेटफॉर्म बदलाव और एस्केलेशन',
    all: 'सभी',
    active: 'सक्रिय',
    allClear: 'सब सामान्य',
    emptyDesc:
      'इस दृश्य में कोई अलर्ट नहीं है। देरी या प्लेटफॉर्म बदलने पर सूचना यहाँ दिखेगी।',
  },
  settings: {
    title: 'सेटिंग्स और प्राथमिकताएं',
    subtitle: 'ऐप की भाषा, बैटरी बचत, GPS सहमति और अलर्ट नियम।',
    languageTitle: 'भाषा (Language)',
    powerTitle: 'बैटरी और टेलीमेट्री',
    batteryTitle: 'बैटरी सेवर मोड',
    batteryDesc: 'रात की यात्राओं में लाइव अपडेट को 15 सेकंड अंतराल पर चलाता है।',
    gpsTitle: 'फोरग्राउंड GPS सहमति',
    gpsDesc: 'ऐप खुले रहने पर ट्रेन की गति और स्टेशन निकटता को सटीक बनाता है।',
    notificationsTitle: 'सूचनाएं (Notifications)',
    highRiskAlertsLabel: 'उच्च जोखिम कनेक्शन अलर्ट (< 60%)',
    savedBanner: 'प्राथमिकताएं सहेजी गईं।',
  },
  planB: {
    eyebrow: 'IRCTC बाहरी चेकआउट',
    title: 'प्लान B रिकवरी विकल्प',
    note: 'जब तक आप IRCTC पर बुकिंग की पुष्टि नहीं करते, तब तक आपकी मूल और वैकल्पिक दोनों ट्रेनें ट्रैक की जाती हैं।',
    redirectReady: 'IRCTC खोज लिंक तैयार है:',
    continueIrctc: 'IRCTC पर जाएं ↗',
    loading: 'वैकल्पिक ट्रेनें लोड हो रही हैं...',
    empty: 'अभी कोई वैकल्पिक ट्रेन उपलब्ध नहीं है।',
    recommended: 'सुझावित',
    feasibility: 'संभावना',
    buffer: 'बफर',
    seats: 'सीटें',
    duration: 'अवधि',
    fareEst: 'अनुमानित किराया',
    iveBooked: 'मैंने बुक कर लिया',
    confirming: 'पुष्टि हो रही है...',
    confirmedPrefix: 'पुष्ट ·',
  },
  station: {
    eyebrow: 'इनडोर स्टेशन मानचित्र',
    titlePrefix: 'स्टेशन सहायता',
    fromPlatform: 'आगमन प्लेटफॉर्म',
    toPlatform: 'प्रस्थान प्लेटफॉर्म',
    stepFree: 'स्टेप-फ्री मार्ग (लिफ्ट / रैंप)',
    concourseHeading: 'कॉनकोर्स और प्लेटफॉर्म',
    calculating: 'सबसे छोटा मार्ग निकाला जा रहा है...',
    distance: 'दूरी',
    estWalk: 'अनुमानित समय',
    pace: 'गति',
    access: 'सुविधा',
    stepFreeVal: 'स्टेप-फ्री',
    stairsVal: 'सीढ़ियाँ',
    turnByTurn: 'कदम-दर-कदम दिशा-निर्देश',
  },
  circle: {
    eyebrow: 'बिना लॉगिन परिवार दृश्य',
    title: 'यात्रा सर्कल शेयर',
    generating: 'अस्थायी शेयर लिंक बनाया जा रहा है...',
    tempLink: 'अस्थायी शेयर लिंक',
    copyLink: 'लिंक कॉपी करें',
    copied: 'कॉपी हो गया',
    expiresPrefix: 'समाप्ति:',
    privacyNote: 'PNR, कोच, सीट और निजी सत्र जानकारी हटा दी जाती है।',
    publicView: 'सार्वजनिक परिवार दृश्य',
    connectionSurvival: 'कनेक्शन बचने की संभावना',
    routeLegs: 'रूट ट्रेनें',
    error: 'शेयर लिंक नहीं बन सका।',
  },
  offline: {
    eyebrow: 'स्थानीय डिवाइस कैश',
    title: 'ऑफलाइन यात्रा कार्ड',
    empty:
      'अभी कोई ऑफलाइन स्नैपशॉट सहेजा नहीं गया है। ऑनलाइन होने पर यात्रा खोलें।',
    offlinePrefix: 'ऑफलाइन मोड — ',
    lastKnown: 'अंतिम ज्ञात स्थिति',
    disclaimer:
      'डिवाइस में सहेजा गया। नेटवर्क न होने पर नीचे दिया गया समय अंतिम सिंक के अनुसार है, लाइव नहीं।',
    cachedJourney: 'सहेजी गई यात्रा',
    lastKnownSurvival: 'अंतिम ज्ञात संभावना',
    projectedBuffer: 'अनुमानित बफर',
    savedLegs: 'सहेजी गई ट्रेनें',
    cachedTopPlanB: 'सहेजा गया शीर्ष प्लान B',
  },
};

export function getTranslations(lang: AppLanguage): Translations {
  return lang === 'hi' ? HI : EN;
}
