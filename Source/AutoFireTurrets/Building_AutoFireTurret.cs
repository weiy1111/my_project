using System.Collections.Generic;
using System.Text;
using RimWorld;
using Verse;
using Verse.AI;

namespace AutoFireTurrets
{
    [StaticConstructorOnStartup]
    public class Building_AutoFireTurret : Building_TurretGun, IThingHolder
    {
        protected ThingOwner innerContainer;
        private bool autoFireMode = true;

        public Building_AutoFireTurret()
        {
            innerContainer = new ThingOwner<Thing>(this, false, LookMode.Deep, true);
        }

        public override void SpawnSetup(Map map, bool respawningAfterLoad)
        {
            base.SpawnSetup(map, respawningAfterLoad);
            if (respawningAfterLoad && !autoFireMode && innerContainer.Count == 0)
            {
                ResetAutoTargeting();
            }
        }

        public bool AutoFireMode
        {
            get { return autoFireMode; }
            set
            {
                if (autoFireMode == value)
                {
                    return;
                }
                autoFireMode = value;
                if (!autoFireMode && innerContainer.Count == 0)
                {
                    ResetAutoTargeting();
                }
            }
        }

        public bool CanEnter
        {
            get { return innerContainer.Count == 0; }
        }

        public Pawn PawnInside
        {
            get
            {
                if (innerContainer == null || innerContainer.Count == 0)
                {
                    return null;
                }
                for (int i = 0; i < innerContainer.Count; i++)
                {
                    Pawn pawn = innerContainer[i] as Pawn;
                    if (pawn != null)
                    {
                        return pawn;
                    }
                }
                return null;
            }
        }

        protected override void Tick()
        {
            if (innerContainer.Count > 0)
            {
                base.Tick();
                innerContainer.DoTick();
                Pawn pawn = PawnInside;
                if (pawn != null && (ShouldGetOut() || pawn.Downed || pawn.InMentalState || pawn.Dead))
                {
                    GetOut();
                }
            }
            else if (autoFireMode)
            {
                base.Tick();
            }
        }

        public override string GetInspectString()
        {
            StringBuilder builder = new StringBuilder();
            string inspectString = base.GetInspectString();
            if (!string.IsNullOrEmpty(inspectString))
            {
                builder.AppendLine(inspectString);
            }
            builder.AppendLine(Translator.Translate(autoFireMode ? "AFT.AutoFireModeOn" : "AFT.AutoFireModeOff").ToString());
            Pawn pawn = PawnInside;
            if (pawn != null)
            {
                builder.AppendLine(Translator.Translate("AFT.CurrentOperator").ToString() + ": " + pawn.LabelShort);
            }
            return GenText.TrimEndNewlines(builder.ToString());
        }

        private bool ShouldGetOut()
        {
            Pawn pawn = PawnInside;
            if (pawn == null || pawn.needs == null || pawn.needs.food == null || pawn.needs.rest == null)
            {
                return false;
            }
            if (pawn.needs.food.CurLevel <= 0.1f && pawn.needs.rest.CurLevel <= 0.1f)
            {
                return !GenHostility.AnyHostileActiveThreatToPlayer(Map, false, false);
            }
            return false;
        }

        public override IEnumerable<Gizmo> GetGizmos()
        {
            foreach (Gizmo gizmo in base.GetGizmos())
            {
                yield return gizmo;
            }
            if (Faction == Faction.OfPlayer)
            {
                Command_Toggle toggle = new Command_Toggle();
                toggle.defaultLabel = Translator.Translate("AFT.ToggleAutoFire").ToString();
                toggle.defaultDesc = Translator.Translate("AFT.ToggleAutoFireDesc").ToString();
                toggle.isActive = () => autoFireMode;
                toggle.toggleAction = delegate { autoFireMode = !autoFireMode; };
                yield return toggle;

                if (innerContainer.Count > 0)
                {
                    Command_Action exit = new Command_Action();
                    exit.defaultLabel = Translator.Translate("AFT.ExitTurret").ToString();
                    exit.defaultDesc = Translator.Translate("AFT.ExitTurretDesc").ToString();
                    exit.action = delegate { GetOut(); };
                    yield return exit;
                }
            }
        }

        public override IEnumerable<FloatMenuOption> GetFloatMenuOptions(Pawn myPawn)
        {
            foreach (FloatMenuOption option in base.GetFloatMenuOptions(myPawn))
            {
                yield return option;
            }
            if (innerContainer.Count > 0)
            {
                yield break;
            }
            if (!myPawn.CanReach(this, PathEndMode.InteractionCell, Danger.Deadly))
            {
                yield return new FloatMenuOption(Translator.Translate("AFT.CannotUseNoPath").ToString(), null);
                yield break;
            }
            FloatMenuOption enterOption = new FloatMenuOption(Translator.Translate("AFT.EnterTurret").ToString(), delegate
            {
                Job job = JobMaker.MakeJob(AFT_DefOf.AFT_EnterTurret, this);
                myPawn.jobs.TryTakeOrderedJob(job);
            });
            yield return FloatMenuUtility.DecoratePrioritizedTask(enterOption, myPawn, (LocalTargetInfo)this, "ReservedBy", null);
        }

        public ThingOwner GetDirectlyHeldThings()
        {
            return innerContainer;
        }

        public void GetChildHolders(List<IThingHolder> outChildren)
        {
            ThingOwnerUtility.AppendThingHoldersFromThings(outChildren, (IList<Thing>)GetDirectlyHeldThings());
        }

        public override void ExposeData()
        {
            base.ExposeData();
            Scribe_Values.Look(ref autoFireMode, "autoFireMode", true, false);
            Scribe_Deep.Look<ThingOwner>(ref innerContainer, "innerContainer", new object[] { this });
            if (innerContainer == null)
            {
                innerContainer = new ThingOwner<Thing>(this, false, LookMode.Deep, true);
            }
        }

        public virtual bool Accepts(Thing thing)
        {
            return innerContainer.CanAcceptAnyOf(thing, true);
        }

        public virtual bool TryAcceptThing(Thing thing)
        {
            if (!Accepts(thing))
            {
                return false;
            }
            if (thing.holdingOwner != null)
            {
                thing.holdingOwner.TryTransferToContainer(thing, innerContainer, thing.stackCount, true);
                return true;
            }
            return innerContainer.TryAdd(thing, true);
        }

        public override void Destroy(DestroyMode mode = DestroyMode.Vanish)
        {
            GetOut();
            base.Destroy(mode);
        }

        private void ResetAutoTargeting()
        {
            currentTargetInt = LocalTargetInfo.Invalid;
            burstWarmupTicksLeft = 0;
        }

        public virtual void GetOut()
        {
            if (innerContainer != null && innerContainer.Count > 0)
            {
                innerContainer.TryDropAll(InteractionCell, Map, ThingPlaceMode.Near, null, null, true);
            }
            if (!autoFireMode)
            {
                ResetAutoTargeting();
            }
        }
    }
}
