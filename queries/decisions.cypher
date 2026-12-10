// Every booking's current and past decisions, and the claims each relied on.
// B4's past decision (D4-old) relied on the east claim; its current one (D4-current) relies on west.
MATCH (b:Booking)-[link:HAS_CURRENT_DECISION|HAD_DECISION]->(d:Decision)-[:RELIED_ON]->(k:Claim)
RETURN b.id AS booking,
       CASE type(link) WHEN 'HAS_CURRENT_DECISION' THEN 'current' ELSE 'past' END AS status,
       d.id AS decision, k.id AS relied_on
ORDER BY booking, status, decision;
