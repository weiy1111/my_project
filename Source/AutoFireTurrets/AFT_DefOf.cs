using RimWorld;
using Verse;
using Verse.AI;

namespace AutoFireTurrets
{
    [DefOf]
    public static class AFT_DefOf
    {
        public static JobDef AFT_EnterTurret;

        static AFT_DefOf()
        {
            DefOfHelper.EnsureInitializedInCtor(typeof(AFT_DefOf));
        }
    }
}
