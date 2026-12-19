/* Selia C08 — SYNTHETIC design-review dataset. Every value here is invented for layout review only:
   no real customer, price, revenue or prediction. Pages render it under a visible "Données synthétiques"
   notice and tag each figure with its provenance class (observed / heuristic / model) as production will. */
(function () {
  'use strict';
  var months = ['Jan', 'Fév', 'Mar', 'Avr', 'Mai', 'Juin', 'Juil', 'Août', 'Sep', 'Oct', 'Nov', 'Déc'];
  window.C08Data = {
    synthetic: true,
    revenue: { label: 'Chiffre d’affaires facturé', currency: 'MAD', months: months,
      values: [412, 398, 455, 470, 438, 502, 489, 531, 518, 560, 574, 603], total: 5950, deltaPct: 7.1 },
    forecast: { months: ['Jan', 'Fév', 'Mar'], mid: [612, 628, 641], low: [570, 572, 568], high: [655, 690, 718] },
    pipeline: [
      { stage: 'Découverte', count: 42, value: 1180 },
      { stage: 'Qualification', count: 27, value: 960 },
      { stage: 'Proposition', count: 16, value: 840 },
      { stage: 'Négociation', count: 9, value: 610 },
      { stage: 'Gagné (30 j)', count: 6, value: 395 }
    ],
    temperature: { hot: 14, warm: 31, cold: 48, nurture: 19, optout: 4 },
    kpis: [
      { label: 'Opportunités qualifiées', value: '27', note: '+5 sur 30 jours', prov: 'observed' },
      { label: 'Taux de conversion appel → devis', value: '18,4 %', note: '112 appels analysés', prov: 'observed' },
      { label: 'Délai moyen de décision', value: '9,6 j', note: 'devis envoyés → décision', prov: 'observed' },
      { label: 'Score moyen des prospects chauds', value: '78', note: 'score de qualification, non calibré', prov: 'heuristic' }
    ],
    calls: [
      { who: 'Karim B.', org: 'Boulangerie Atlas', lang: 'Darija', dur: '6:42', outcome: 'Devis demandé', temp: 'hot', when: '09:12' },
      { who: 'Sophie L.', org: 'Clinique Horizon', lang: 'Français', dur: '11:05', outcome: 'Objection prix', temp: 'warm', when: '08:47' },
      { who: 'Youssef A.', org: 'Transports Ziz', lang: 'Arabizi', dur: '3:18', outcome: 'Rappel autorisé', temp: 'warm', when: 'Hier' },
      { who: 'Nadia R.', org: 'Hôtel Médina', lang: 'Français', dur: '2:01', outcome: 'Opposition au contact', temp: 'optout', when: 'Hier' }
    ],
    followups: [
      { what: 'Envoyer la fiche technique demandée', who: 'Karim B.', due: 'Aujourd’hui', allowed: true },
      { what: 'Rappeler après le comité d’achat', who: 'Sophie L.', due: '19/12', allowed: true },
      { what: 'Aucun suivi — opposition enregistrée', who: 'Nadia R.', due: '—', allowed: false }
    ],
    recommendations: [
      { action: 'Préparer un devis', target: 'Boulangerie Atlas', why: 'Besoin exprimé, budget confirmé, délai < 30 jours.', evidence: '« On a besoin de deux fours avant le ramadan »', kind: 'heuristic' },
      { action: 'Demander une information manquante', target: 'Clinique Horizon', why: 'Décideur final inconnu ; objection prix non résolue.', evidence: '« Je dois voir avec la direction »', kind: 'heuristic' },
      { action: 'Aucune action', target: 'Hôtel Médina', why: 'Opposition explicite au contact : suivi bloqué.', evidence: '« Ne me rappelez plus »', kind: 'observed' }
    ],
    reps: [
      { name: 'Amina V.', calls: 38, quotes: 9, won: 4 },
      { name: 'Omar S.', calls: 31, quotes: 7, won: 3 },
      { name: 'Agent vocal IA', calls: 112, quotes: 21, won: 0, note: 'les devis IA restent soumis à approbation' }
    ],
    prospects: [
      { id: 'P-1001', name: 'Karim B.', org: 'Boulangerie Atlas', sector: 'Agroalimentaire', city: 'Fès', temp: 'hot', score: 84, stage: 'Proposition', owner: 'Amina V.', last: 'Appel · 09:12', consent: 'Autorisé', value: 148 },
      { id: 'P-1002', name: 'Sophie L.', org: 'Clinique Horizon', sector: 'Santé', city: 'Rabat', temp: 'warm', score: 61, stage: 'Qualification', owner: 'Omar S.', last: 'Appel · 08:47', consent: 'Autorisé', value: 320 },
      { id: 'P-1003', name: 'Youssef A.', org: 'Transports Ziz', sector: 'Logistique', city: 'Errachidia', temp: 'warm', score: 57, stage: 'Découverte', owner: 'Agent IA', last: 'Appel · hier', consent: 'Rappel le 19/12', value: 95 },
      { id: 'P-1004', name: 'Leïla M.', org: 'Studio Kenza', sector: 'Mode', city: 'Casablanca', temp: 'cold', score: 28, stage: 'Découverte', owner: 'Amina V.', last: 'E-mail · 12/12', consent: 'Autorisé', value: 40 },
      { id: 'P-1005', name: 'Hassan T.', org: 'Coopérative Argane', sector: 'Cosmétique', city: 'Agadir', temp: 'nurture', score: 45, stage: 'Qualification', owner: 'Omar S.', last: 'WhatsApp · 10/12', consent: 'Autorisé', value: 75 },
      { id: 'P-1006', name: 'Nadia R.', org: 'Hôtel Médina', sector: 'Hôtellerie', city: 'Marrakech', temp: 'optout', score: 66, stage: 'Négociation', owner: 'Amina V.', last: 'Appel · hier', consent: 'Opposition', value: 210 },
      { id: 'P-1007', name: 'Mehdi K.', org: 'BTP Rif', sector: 'Construction', city: 'Tanger', temp: 'hot', score: 79, stage: 'Négociation', owner: 'Omar S.', last: 'Visio · 13/12', consent: 'Autorisé', value: 540 },
      { id: 'P-1008', name: 'Salma E.', org: 'École Nour', sector: 'Éducation', city: 'Meknès', temp: 'cold', score: 22, stage: 'Découverte', owner: 'Agent IA', last: 'Formulaire · 09/12', consent: 'Autorisé', value: 30 }
    ],
    transcript: [
      { who: 'agent', text: 'Bonjour, ici l’assistant vocal de Atelier Nord. Cet appel est enregistré et je suis une IA. Comment puis-je vous aider ?' },
      { who: 'client', text: 'Salam, bghit n3ref taman dyal l-four l-kbir, wach kayn f stock ?', lang: 'Darija', tag: 'Intention : prix + disponibilité' },
      { who: 'agent', text: 'Wa3likoum salam. Le grand four est disponible : 3 unités en stock d’après l’inventaire. Le prix exact sera calculé par le service devis. C’est pour quelle utilisation ?' },
      { who: 'client', text: 'Pour la boulangerie, on a besoin de deux fours avant le ramadan. Mais c’est un peu cher par rapport au concurrent.', tag: 'Objection : prix', signal: 'Besoin daté' },
      { who: 'agent', text: 'Je comprends. Je peux vous proposer un devis pour deux unités avec la garantie étendue, et un conseiller pourra étudier une remise éventuelle.' }
    ],
    context: {
      strategy: 'B2C consultatif · valeur avant prix',
      intent: 'Achat — prix et disponibilité',
      language: 'Darija ↔ Français (alternance)',
      objections: ['Prix vs concurrent'],
      nextAction: 'Préparer un devis (2 unités) — approbation manager',
      qualification: [
        { k: 'Besoin', v: 'Confirmé', ev: '« deux fours avant le ramadan »', conf: 0.9 },
        { k: 'Budget', v: 'Partiel', ev: '« un peu cher »', conf: 0.5 },
        { k: 'Délai', v: 'Avant le ramadan', ev: 'date relative extraite', conf: 0.8 },
        { k: 'Décideur', v: 'Probable', ev: 'propriétaire déclaré', conf: 0.6 },
        { k: 'Contact', v: 'Autorisé', ev: 'consentement verbal 09:14', conf: 1 }
      ]
    },
    scoring: {
      model: { name: 'lead-score', version: 'v0.3', trained: 'Laboratoire MLOps', calibration: 'Non calibré — aucune validation commerciale réelle', features: 14 },
      distribution: [3, 6, 11, 15, 18, 16, 12, 9, 6, 4],
      explain: [
        { f: 'Besoin daté exprimé', w: 0.31 }, { f: 'Demande de prix', w: 0.22 }, { f: 'Taille de l’entreprise', w: 0.12 },
        { f: 'Objection prix non résolue', w: -0.14 }, { f: 'Délai depuis le dernier contact', w: -0.08 }
      ],
      churn: [
        { org: 'Pharmacie Oasis', risk: 0.71, why: 'Commandes −40 % sur 90 jours ; 2 tickets ouverts' },
        { org: 'Garage Atlas', risk: 0.48, why: 'Aucun achat depuis 64 jours' },
        { org: 'Café Zellige', risk: 0.22, why: 'Activité stable' }
      ],
      funnel: [ { s: 'Appels', n: 112 }, { s: 'Qualifiés', n: 46 }, { s: 'Devis', n: 21 }, { s: 'Acceptés', n: 7 } ]
    }
  };
})();
