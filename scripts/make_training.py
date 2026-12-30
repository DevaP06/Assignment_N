"""Write nugen/training.jsonl: description/answer pairs for alignment, each checked by the real validator.

  python scripts/make_training.py

No evaluation, sample or prompt-example resource may appear here; tests/test_scripts.py enforces that.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.blueprint import validate  # noqa: E402

OUT = ROOT / "nugen" / "training.jsonl"

# collection, fields
PLAIN = [
    ("vendors", "company string, verified boolean"), ("recipes", "title string, servings integer"),
    ("badges", "label string"), ("robots", "model string, online boolean, battery integer"),
    ("islands", "name string, population integer"), ("coupons", "code string, percent integer, enabled boolean"),
]
# parent, parent fields, child, child fields, reference
LINKED = [
    ("shelters", "city string", "pets", "nickname string", "shelter_id"),
    ("farms", "name string, organic boolean", "crops", "variety string, hectares integer", "farm_id"),
    ("galleries", "name string", "paintings", "title string, year integer", "gallery_id"),
    ("orchestras", "name string", "musicians", "stage_name string", "orchestra_id"),
    ("countries", "name string", "cities", "name string, population integer", "country_id"),
    ("bakeries", "name string", "cakes", "flavor string, vegan boolean", "bakery_id"),
]
# collection, fields, initial, edges
FLOWS = [
    ("invoices", "number string", "UNPAID", "settle UNPAID SETTLED"),
    ("reviews", "comment string, stars integer", "PENDING", "publish PENDING PUBLISHED, hide PUBLISHED PENDING"),
    ("contracts", "party string", "DRAFT", "sign DRAFT SIGNED, expire SIGNED EXPIRED, discard DRAFT DISCARDED"),
    ("doors", "code string", "LOCKED", "unlock LOCKED UNLOCKED, lock UNLOCKED LOCKED"),
    ("orders", "reference string", "PLACED", "pack PLACED PACKED, ship PACKED SHIPPED, abort PLACED ABORTED"),
    ("elections", "title string, seats_open integer", "SCHEDULED", "open_polls SCHEDULED OPEN, close_polls OPEN CLOSED"),
    ("machines", "serial string", "IDLE", "power_on IDLE ACTIVE, power_off ACTIVE IDLE, scrap IDLE SCRAPPED"),
    ("articles_queue", "headline string", "DRAFT", "submit DRAFT REVIEW, reject REVIEW DRAFT, publish REVIEW PUBLISHED"),
    ("claims", "claimant string, amount integer", "FILED", "approve FILED APPROVED, deny FILED DENIED"),
    ("batches", "label string", "MIXING", "bake MIXING BAKING, cool BAKING COOLED"),
]
# parent, parent fields, counter, child, child fields, reference, initial, other edges, release action, release states, final
STOCKED = [
    ("gyms", "name string", "lockers", "rentals", "member string", "gym_id", "ACTIVE", "", "hand_back", "ACTIVE", "ENDED"),
    ("boats", "name string", "berths", "cabins", "sailor string", "boat_id", "HELD", "board HELD ABOARD", "leave_boat", "HELD ABOARD", "GONE"),
    ("workshops", "topic string", "benches", "signups", "maker string", "workshop_id", "JOINED", "", "drop_out", "JOINED", "DROPPED"),
    ("hotels", "name string", "rooms_free", "bookings_hotel", "guest string", "hotel_id", "BOOKED", "arrive BOOKED STAYING", "check_out", "BOOKED STAYING", "CLOSED"),
    ("servers", "region string", "licenses", "leases", "tenant string", "server_id", "GRANTED", "", "revoke", "GRANTED", "REVOKED"),
    ("cinemas", "name string", "chairs", "reservations", "viewer string", "cinema_id", "PENDING", "confirm PENDING CONFIRMED", "cancel", "PENDING CONFIRMED", "CANCELLED"),
    ("toolrooms", "site string", "drills", "checkouts", "worker string", "toolroom_id", "OUT", "", "bring_back", "OUT", "BACK"),
    ("festivals", "name string", "stalls", "vendorships", "trader string", "festival_id", "APPLIED", "approve APPLIED APPROVED", "withdraw", "APPLIED APPROVED", "WITHDRAWN"),
    ("labs", "name string", "microscopes", "sessions_lab", "student string", "lab_id", "STARTED", "", "finish", "STARTED", "FINISHED"),
    ("marinas", "harbor string", "moorings", "dockings", "vessel string", "marina_id", "RESERVED", "dock RESERVED DOCKED", "depart", "RESERVED DOCKED", "DEPARTED"),
    ("offices", "floor integer", "desks", "seatings", "employee string", "office_id", "ASSIGNED", "", "vacate", "ASSIGNED", "VACATED"),
    ("flights", "code string", "seats_left", "tickets_air", "traveler string", "flight_id", "ISSUED", "board ISSUED BOARDED", "refund", "ISSUED", "REFUNDED"),
    ("kitchens", "name string", "ovens", "slots_oven", "cook string", "kitchen_id", "TAKEN", "", "free_up", "TAKEN", "FREED"),
    ("arenas", "name string", "boxes", "holds", "sponsor string", "arena_id", "OPENED", "lock_in OPENED LOCKED", "give_up", "OPENED", "GIVEN_UP"),
]
CLARIFY = [
    ("Charge customers' credit cards through a real bank when they subscribe.", "MockFlow cannot charge real cards. Should subscriptions be simulated records with a status instead?"),
    ("Email every user a receipt after each purchase.", "MockFlow cannot send email. Should a purchase be stored as a simulated record only?"),
    ("Every night at midnight, expire old vouchers automatically.", "Scheduled jobs are not supported. Should expiring a voucher be an action that a client calls?"),
    ("A visitor picks how many lockers to take in one rental, and all of them come back on return.", "Each record can hold exactly one unit, not a chosen quantity. Should one rental equal one locker?"),
    ("Compute the delivery price from distance, weight and fuel cost.", "Formulas are not supported. Should the price be an integer field supplied by the client?"),
    ("Reserve three machines at once for each job and free all three afterwards.", "Each record can hold exactly one unit. Should a job reserve a single machine?"),
    ("Tickets have a limit but take one from the limit only when they are confirmed.", "A unit can only be taken when the record is created. Should creating a ticket take the unit?"),
    ("Forward every new record to our partner's web service.", "MockFlow cannot call external services. Should the records only be stored locally?"),
    ("Let a gym rental hold a number of towels the member chooses, returned together later.", "Each record can hold exactly one unit, not a chosen quantity. Should one rental equal one towel?"),
    ("Post a message to the live company chat whenever a door is unlocked.", "MockFlow cannot send messages to live services. Should unlocking only change the door's status?"),
]


def fields(text: str) -> dict:
    return {k: v for k, v in (f.split() for f in text.split(", "))}


def edges(text: str) -> list[dict]:
    return [dict(zip(("action", "from", "to"), e.split())) for e in text.split(", ") if e]


def flow(initial: str, moves: list[dict]) -> dict:
    states = list(dict.fromkeys([initial, *(s for m in moves for s in (m["from"], m["to"]))]))
    return {"initial": initial, "states": states, "transitions": moves}


def layout(bp: dict) -> str:
    """The same line layout as the example in the system prompt."""
    def item(r):
        lines = [f'      "name": {json.dumps(r["name"])}', f'      "fields": {json.dumps(r["fields"])}']
        if wf := r.get("workflow"):
            moves = ",\n".join("          " + json.dumps(t) for t in wf["transitions"])
            lines.append(f'      "workflow": {{\n        "initial": {json.dumps(wf["initial"])},\n'
                         f'        "states": {json.dumps(wf["states"])},\n        "transitions": [\n{moves}\n        ]\n      }}')
        if cap := r.get("capacity"):
            lines.append(f'      "capacity": {json.dumps(cap)}')
        return "    {\n" + ",\n".join(lines) + "\n    }"
    return (f'{{\n  "version": 1,\n  "name": {json.dumps(bp["name"])},\n  "resources": [\n'
            + ",\n".join(item(r) for r in bp["resources"]) + "\n  ]\n}")


def spoken(text: str) -> str:
    return " and ".join(text.rsplit(", ", 1))


def moves_text(moves: list[dict], style: int) -> str:
    return " ".join(f"{'Action ' if style else ''}{m['action']} moves {m['from']} to {m['to']}." for m in moves)


def pairs():
    def bp(name, *resources):
        return {"version": 1, "name": name.replace("_", " ").capitalize(), "resources": list(resources)}

    for i, (name, f) in enumerate(PLAIN):
        text = [f"Create {name} with {spoken(f)}. No workflow.", f"I need {name}. Each has {spoken(f)}."][i % 2]
        yield text, bp(name, {"name": name, "fields": fields(f)})
    for i, (parent, pf, child, cf, ref) in enumerate(LINKED):
        text = [f"Create {parent} with {spoken(pf)}. Create {child} with {spoken(cf)} and {ref} referencing {parent}. No workflow.",
                f"Make {parent} with {spoken(pf)} and {child} with {ref} pointing to {parent} and {spoken(cf)}. Nothing changes state."][i % 2]
        yield text, bp(parent, {"name": parent, "fields": fields(pf)},
                       {"name": child, "fields": fields(cf) | {ref: f"ref:{parent}"}})
    for style in (0, 1):
        for name, f, initial, e in FLOWS:
            text = f"Create {name} with {spoken(f)}. {['Start', 'New records start'][style]} {initial}. {moves_text(edges(e), style)} No other actions."
            yield text, bp(name, {"name": name, "fields": fields(f), "workflow": flow(initial, edges(e))})
    for style in (0, 1):
        for parent, pf, counter, child, cf, ref, initial, other, release, sources, final in STOCKED:
            back = [{"action": release, "from": s, "to": final} for s in sources.split()]
            middle = f" {moves_text(edges(other), style)}" if other else ""
            origin = sources.replace(" ", " or ")
            text = [
                f"Create {parent} with {pf} and {counter} integer. Create {child} with {ref} referencing {parent} and {cf}. "
                f"Creating one takes one of {counter} and starts {initial}.{middle} {release} moves {origin} to {final} and restores one.",
                f"We run {parent}: {pf}, {counter} integer. {child} have {cf} and {ref} which refers to {parent}. A new record begins {initial} "
                f"and immediately uses one unit of {counter}.{middle} Action {release} from {origin} goes to {final} and gives the unit back. Nothing else is allowed.",
            ][style]
            yield text, bp(parent, {"name": parent, "fields": fields(f"{pf}, {counter} integer")},
                           {"name": child, "fields": {ref: f"ref:{parent}"} | fields(cf),
                            "workflow": flow(initial, edges(other) + back),
                            "capacity": {"ref": ref, "counter": counter, "release_on": release}})
    for text, note in CLARIFY:
        yield text, {"clarification": note}


def main():
    lines = []
    for question, answer in pairs():
        if "clarification" in answer:
            text = json.dumps(answer)
        else:
            text = layout(answer)
            assert validate(json.loads(text)).to_dict() == answer
        lines.append(json.dumps({"question": question, "answer": text}))
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(lines)} validated pairs written to {OUT}")


if __name__ == "__main__":
    main()
