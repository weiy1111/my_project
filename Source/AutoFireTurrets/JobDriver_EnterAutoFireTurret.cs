using System.Collections.Generic;
using Verse;
using Verse.AI;

namespace AutoFireTurrets
{
    public class JobDriver_EnterAutoFireTurret : JobDriver
    {
        private const TargetIndex TurretInd = TargetIndex.A;

        public override bool TryMakePreToilReservations(bool errorOnFailed)
        {
            return this.pawn.Reserve(this.job.GetTarget(TurretInd), this.job, 1, -1, null, errorOnFailed);
        }

        protected override IEnumerable<Toil> MakeNewToils()
        {
            this.FailOnDespawnedOrNull(TurretInd);
            yield return Toils_Goto.GotoThing(TurretInd, PathEndMode.InteractionCell);
            Toil wait = Toils_General.Wait(60, TurretInd);
            wait.FailOnCannotTouch(TurretInd, PathEndMode.InteractionCell);
            wait.WithProgressBarToilDelay(TurretInd, false, -0.5f);
            yield return wait;

            Toil enter = new Toil();
            enter.initAction = delegate
            {
                Pawn actor = this.pawn;
                Building_AutoFireTurret turret = actor.CurJob.targetA.Thing as Building_AutoFireTurret;
                if (turret == null)
                {
                    return;
                }
                actor.DeSpawn(DestroyMode.Vanish);
                if (!turret.TryAcceptThing(actor))
                {
                    GenSpawn.Spawn(actor, turret.InteractionCell, turret.Map, WipeMode.Vanish);
                }
            };
            enter.defaultCompleteMode = ToilCompleteMode.Instant;
            yield return enter;
        }
    }
}
