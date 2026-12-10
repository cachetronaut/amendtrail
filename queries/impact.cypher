// Which bookings need review when correction C1 is applied?
// Current decision -> relied-on claim <- withdrawn by C1, plus the quoted line the claim cites.
MATCH (c:Correction {id: 'C1'})-[:WITHDRAWS]->(k:Claim)<-[:RELIED_ON]-(d:Decision)<-[:HAS_CURRENT_DECISION]-(b:Booking)
OPTIONAL MATCH (k)-[:CITES]->(p:Passage)-[:IN_REVISION]->(r:Revision)
RETURN b.id AS booking, d.id AS decision, k.id AS claim,
       r.source_ref + ':' + toString(p.first_line) AS quoted, p.quote AS quote
ORDER BY booking, claim, quoted;
