"""
Enriches data/poses.json and data/surya_namaskar.json with complete clinical-grade
educational metadata (target muscles, breathing instructions, common mistakes,
contraindications, beginner modifications, and advanced variations) without altering
any pose IDs, names, or validated biomechanical joint angle rules.
"""

import json
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
POSES_PATH = BASE_DIR / "data" / "poses.json"
SURYA_PATH = BASE_DIR / "data" / "surya_namaskar.json"

CORE_ENRICHMENT = {
    "Tadasana": {
        "target_muscles": ["Quadriceps", "Core stabilizers", "Calves", "Erector spinae"],
        "breathing_instructions": "Inhale gently to lengthen through the crown of the head; exhale to ground evenly through all four corners of both feet.",
        "common_mistakes": ["Locking knees rigidly backward", "Shrugging shoulders up toward the ears", "Over-arching the lower back"],
        "contraindications": "Severe vertigo, acute ankle sprains, or unmanaged low blood pressure during prolonged standing.",
        "beginner_modifications": "Stand with feet hip-width apart or back lightly touching a wall for proprioceptive alignment.",
        "advanced_variations": "Close the eyes while maintaining weight balance or raise arms overhead into Urdhva Hastasana.",
    },
    "Virabhadrasana II": {
        "target_muscles": ["Quadriceps", "Gluteus medius", "Hip adductors", "Deltoids", "Core"],
        "breathing_instructions": "Inhale to expand across the collarbones and fingertips; exhale to sink steadily into the front thigh toward 90 degrees.",
        "common_mistakes": ["Letting the front knee collapse inward past the big toe", "Leaning torso forward toward the front leg", "Creeping shoulders up toward neck"],
        "contraindications": "Acute knee meniscus injury, recent hip replacement, or high blood pressure (avoid long holds with raised arms).",
        "beginner_modifications": "Shorten the stance length or perform seated Warrior II variations along a chair edge.",
        "advanced_variations": "Deepen the lunge until the front thigh is fully parallel to the mat or transition smoothly into Reverse Warrior.",
    },
    "Vrikshasana": {
        "target_muscles": ["Gluteus medius", "Calves", "Ankle stabilizers", "Core", "Inner thighs"],
        "breathing_instructions": "Maintain smooth nasal ujjayi breathing while anchoring gaze (Drishti) on a stationary eye-level point.",
        "common_mistakes": ["Pressing the lifted foot directly sideways against the knee joint", "Collapsing the standing hip outward", "Holding the breath while balancing"],
        "contraindications": "Recent ankle sprain, knee ligament instability, or active inner-ear vertigo.",
        "beginner_modifications": "Keep toes of the lifted foot lightly touching the mat with heel resting on the inner ankle, or stand near a wall.",
        "advanced_variations": "Raise arms overhead into Urdhva Hastasana branches or close eyes briefly for vestibular challenge.",
    },
    "Trikonasana": {
        "target_muscles": ["Hamstrings", "Obliques", "Adductors", "Spine rotators", "Shoulders"],
        "breathing_instructions": "Inhale to lengthen both sides of the waist; exhale to hinge laterally from the hip crease without rounding the ribcage.",
        "common_mistakes": ["Collapsing the upper torso forward toward the floor", "Hyperextending the front knee", "Resting heavy bodyweight on the lower shin"],
        "contraindications": "Cervical disc injury (keep gaze down), acute hamstring tear, or low blood pressure.",
        "beginner_modifications": "Rest the bottom hand on a yoga block placed outside the front shin and shorten the stance.",
        "advanced_variations": "Reach the top arm overhead alongside the ear (Utthita alignment) while keeping both ribs parallel.",
    },
    "Utkatasana": {
        "target_muscles": ["Quadriceps", "Gluteus maximus", "Erector spinae", "Deltoids", "Calves"],
        "breathing_instructions": "Inhale to sweep arms skyward; exhale to sit hips downward and back as weight shifts into the heels.",
        "common_mistakes": ["Letting knees track far forward past toes", "Over-arching the lumbar spine", "Lifting heels off the mat"],
        "contraindications": "Acute patellar tendonitis, knee meniscus tear, or severe lower back pain.",
        "beginner_modifications": "Keep hands at heart center (Anjali Mudra) or place a yoga block between thighs to stabilize knees.",
        "advanced_variations": "Rise onto the balls of the feet while holding the chair depth or add a controlled prayer twist.",
    },
    "Bhujangasana": {
        "target_muscles": ["Erector spinae", "Thoracic extensors", "Triceps", "Chest pectorals"],
        "breathing_instructions": "Inhale slowly to broaden the collarbones and lift the chest forward and up; exhale to soften shoulders down.",
        "common_mistakes": ["Locking elbows straight and jamming the lower back", "Hiking shoulders into ears", "Letting feet splay wide"],
        "contraindications": "Pregnancy, recent abdominal surgery, severe carpal tunnel syndrome, or acute lumbar disc herniation.",
        "beginner_modifications": "Keep forearms resting on the mat in Sphinx Pose (Salamba Bhujangasana) to reduce lumbar compression.",
        "advanced_variations": "Keep hands hovering 1 inch above the mat (Baby Cobra) using pure spinal extensor strength.",
    },
    "Balasana": {
        "target_muscles": ["Hips", "Thighs", "Ankle extensors", "Lower back fascia"],
        "breathing_instructions": "Inhale slowly into the back ribs so the spine widens; exhale deeply to release forehead and jaw tension.",
        "common_mistakes": ["Holding neck tension instead of resting forehead on mat or block", "Forcing hips onto heels despite knee discomfort"],
        "contraindications": "Acute knee flexion injury, late pregnancy (widen knees generously), or acute ankle pain.",
        "beginner_modifications": "Place a rolled blanket behind the knees and rest forehead on a yoga block or stacked fists.",
        "advanced_variations": "Thread one arm beneath the chest for a gentle thoracic shoulder stretch.",
    },
    "Adho Mukha Svanasana": {
        "target_muscles": ["Latissimus dorsi", "Shoulders", "Hamstrings", "Calves", "Core"],
        "breathing_instructions": "Inhale pressing firmly through palms and fingertips; exhale lengthening sit bones high and drawing ribs softly inward.",
        "common_mistakes": ["Rounding the upper back to force heels onto the floor", "Sinking weight solely into the wrists", "Crunching neck upward"],
        "contraindications": "Late-term pregnancy, severe carpal tunnel syndrome, retinal detachment, or unmanaged hypertension.",
        "beginner_modifications": "Bend both knees generously to prioritize a long, neutral spine over straight legs.",
        "advanced_variations": "Transition into Three-Legged Dog (Eka Pada Adho Mukha Svanasana) keeping hips level.",
    },
    "Setu Bandhasana": {
        "target_muscles": ["Gluteus maximus", "Hamstrings", "Spinal extensors", "Anterior chest"],
        "breathing_instructions": "Inhale pressing heels downward; exhale lifting hips skyward while breathing calmly into the expanded ribcage.",
        "common_mistakes": ["Allowing knees to splay wider than hip distance", "Turning the head sideways while neck bears weight"],
        "contraindications": "Acute cervical spine injury, recent neck surgery, or third-trimester pregnancy (long supine holds).",
        "beginner_modifications": "Slide a yoga block horizontally beneath the sacrum for Supported Bridge Pose.",
        "advanced_variations": "Interlace fingers beneath the torso, roll shoulders inward, or extend one leg vertically.",
    },
    "Dhanurasana": {
        "target_muscles": ["Rhomboids", "Erector spinae", "Quadriceps", "Hip flexors", "Pectorals"],
        "breathing_instructions": "Inhale as you kick shins gently back into hands to lift the chest; keep smooth belly-supported breaths.",
        "common_mistakes": ["Splaying knees wider than hip width", "Holding breath during chest lift", "Jerking ankles aggressively"],
        "contraindications": "Abdominal hernia, recent surgery, pregnancy, severe hypertension, or acute lumbar disc injury.",
        "beginner_modifications": "Practice Locusta (Salabhasana) or single-leg half bow (Ardha Dhanurasana) before both ankles.",
        "advanced_variations": "Rock gently with the breath (Dhanurasana rocking) while maintaining steady thigh alignment.",
    },
    "Natarajasana": {
        "target_muscles": ["Standing ankle/quadriceps", "Thoracic extensors", "Shoulders", "Hip flexors"],
        "breathing_instructions": "Inhale to reach the forward arm high and open the chest; exhale kicking backward leg smoothly without rushing.",
        "common_mistakes": ["Collapsing the standing hip outward", "Arching sharply in the lower back without core support", "Dropping the gaze downward"],
        "contraindications": "Acute ankle instability, lower back disc injury, or low blood pressure vertigo.",
        "beginner_modifications": "Loop a yoga strap around the back foot and keep a light fingertip touch on a wall.",
        "advanced_variations": "Flip grip to overhead full King Dancer (Natarajasana) if shoulders and spine are safely warmed.",
    },
    "Sukhasana": {
        "target_muscles": ["Hip external rotators", "Postural spinal stabilizers", "Pelvic floor"],
        "breathing_instructions": "Practice slow equal-ratio breathing (4s inhale through nose, 4s soft exhale) keeping shoulders heavy.",
        "common_mistakes": ["Rounding backward into the lower back", "Hiking knees higher than hip sockets without cushion support"],
        "contraindications": "Acute knee meniscus tear or severe sciatica without seated hip elevation.",
        "beginner_modifications": "Sit on the edge of a folded blanket or bolster so hips elevate above knees.",
        "advanced_variations": "Transition cleanly into Ardha Padmasana (Half Lotus) while maintaining upright spinal length.",
    },
}


def enrich():
    poses = json.loads(POSES_PATH.read_text(encoding="utf-8"))
    for p in poses:
        extra = CORE_ENRICHMENT.get(p.get("name"), {})
        for k, v in extra.items():
            p[k] = v
    POSES_PATH.write_text(json.dumps(poses, indent=2), encoding="utf-8")

    surya = json.loads(SURYA_PATH.read_text(encoding="utf-8"))
    for step in surya:
        name = step.get("name", "")
        step.setdefault("target_muscles", ["Full-body kinetic chain", "Core", "Shoulders", "Hamstrings"])
        step.setdefault("breathing_instructions", step.get("breathing_cue", "Synchronize movement cleanly with nasal inhale or exhale."))
        step.setdefault("common_mistakes", ["Rushing between breath transitions", "Holding breath during extension"])
        step.setdefault("contraindications", step.get("precautions", "Practice smoothly within comfortable joint range."))
        step.setdefault("beginner_modifications", "Soften knees slightly and move at half-speed pace guided by breath.")
        step.setdefault("advanced_variations", "Hold aligned posture 5 full steady breaths with engaged bandhas.")
    SURYA_PATH.write_text(json.dumps(surya, indent=2), encoding="utf-8")
    print(f"Enriched {len(poses)} core poses and {len(surya)} Surya steps.")


if __name__ == "__main__":
    enrich()
