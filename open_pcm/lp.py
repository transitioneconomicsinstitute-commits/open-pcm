"""Thin sparse LP builder on top of HiGHS."""
import numpy as np, scipy.sparse as sp, highspy

class LP:
    """Collects variables, row bounds and coefficients, then solves with HiGHS."""
    def __init__(s):
        s.n=0; s.c=[]; s.lb=[]; s.ub=[]; s.integer=[]; s.m=0; s.rl=[]; s.ru=[]; s.I=[]; s.J=[]; s.V=[]
        s.basis=None; s.reuse=False  # last basis, and whether the next linear solve starts from it (only bounds may have changed)
        s.exclusive=[]  # (charge, discharge, direction) indices: integer only where the relaxed solution uses both
    def var(s,shape,cost=0.,lb=0.,ub=np.inf,integer=False):
        k=int(np.prod(shape)); idx=np.arange(s.n,s.n+k).reshape(shape); s.n+=k
        if integer: s.integer.append(idx.ravel())
        for L,v in ((s.c,cost),(s.lb,lb),(s.ub,ub)): L.append(np.broadcast_to(np.asarray(v,float),shape).ravel())
        return idx
    def rows(s,shape,lo,hi):
        k=int(np.prod(shape)); idx=np.arange(s.m,s.m+k).reshape(shape); s.m+=k
        s.rl.append(np.broadcast_to(np.asarray(lo,float),shape).ravel()); s.ru.append(np.broadcast_to(np.asarray(hi,float),shape).ravel()); return idx
    def a(s,r,j,v=1.):
        r,j,v=np.broadcast_arrays(np.asarray(r),np.asarray(j),np.asarray(v,float)); s.I.append(r.ravel()); s.J.append(j.ravel()); s.V.append(v.ravel())
    def solve(s,method='ipm',tol=None,threads=None,time_limit=None,accept_gap=None,crossover=True,mip_gap=0.01):
        """method: HiGHS solver ('ipm'/'ipx', 'hipo' with highspy-extras, 'simplex', ...). Interior-point methods run with
        crossover by default, because without it HiGHS can report Optimal with dual values (prices) that are not
        dual feasible. crossover=False skips it (faster on very large cases; primal results stay valid, prices may not),
        and retries with crossover if the solve is not optimal. tol: ipm_optimality_tolerance (HiGHS default 1e-8); threads: HiGHS threads.
        time_limit is seconds (unset means no limit). accept_gap, when set, keeps a feasible time-limited solution whose
        relative gap or primal-dual objective error is within it, and does not retry crossover in that case.
        The gap report is left on s.report."""
        accept_gap=gap_limit(accept_gap)
        A=sp.csr_matrix((np.concatenate(s.V),(np.concatenate(s.I),np.concatenate(s.J))),shape=(s.m,s.n))
        lp=highspy.HighsLp(); lp.num_col_=s.n; lp.num_row_=s.m
        lp.col_cost_=np.concatenate(s.c); lp.col_lower_=np.concatenate(s.lb); lp.col_upper_=np.concatenate(s.ub)
        lp.row_lower_=np.concatenate(s.rl); lp.row_upper_=np.concatenate(s.ru)
        lp.a_matrix_.format_=highspy.MatrixFormat.kRowwise; lp.a_matrix_.start_=A.indptr; lp.a_matrix_.index_=A.indices; lp.a_matrix_.value_=A.data
        h=highspy.Highs(); h.setOptionValue('output_flag',False)
        if s.integer:
            if len(s._hard())==0:
                # Storage alone: the linear solve is exact, with true prices, unless it charges and discharges at once.
                integer,s.integer=s.integer,[]
                try:
                    st,x,dual=s.solve(method,tol,threads,time_limit,accept_gap,crossover)
                    if not (st=='Optimal' or within_gap(st,s.report,accept_gap)) or s._one_way(x): return st,x,dual
                    if st=='Optimal':
                        found=s._solve_directions(x,float(np.concatenate(s.c)@x),method,tol,threads,time_limit,accept_gap,crossover,mip_gap)
                        if found is not None: return found
                finally: s.integer=integer
            return s._solve_mip(h,lp,threads,time_limit,accept_gap,mip_gap)
        if s.reuse and s.basis is not None:
            if time_limit is not None: h.setOptionValue('time_limit',max(0.,float(time_limit)))
            if threads: h.setOptionValue('threads',int(threads))
            h.setOptionValue('solver','simplex'); h.passModel(lp); h.setBasis(s.basis); h.run()
            if h.modelStatusToString(h.getModelStatus())=='Optimal':
                s.report=solver_report(h); s.basis=h.getBasis(); sol=h.getSolution()
                return 'Optimal', np.array(sol.col_value), np.array(sol.row_dual)
            h=highspy.Highs(); h.setOptionValue('output_flag',False)
        h.setOptionValue('solver',method)
        ipm=method in ('ipm','ipx','hipo')
        if tol: h.setOptionValue('ipm_optimality_tolerance',float(tol))
        if threads: h.setOptionValue('threads',int(threads))
        if time_limit is not None:
            time_limit=float(time_limit)
            if time_limit<0: raise ValueError('time_limit must be >= 0')
            h.setOptionValue('time_limit',time_limit)
        h.setOptionValue('run_crossover','off' if ipm and not crossover else 'on'); h.passModel(lp); h.run()
        st=h.modelStatusToString(h.getModelStatus()); rep=solver_report(h)
        # A close enough interior-point solution is the result. Otherwise retry with crossover, as before.
        if ipm and st!='Optimal' and not within_gap(st,rep,accept_gap):
            h.setOptionValue('run_crossover','on'); h.run()
            st=h.modelStatusToString(h.getModelStatus()); rep=solver_report(h)
        s.report=rep; basis=h.getBasis(); s.basis=basis if st=='Optimal' and basis.valid else None
        sol=h.getSolution()
        return st, np.array(sol.col_value), np.array(sol.row_dual)

    def fix(s,index,value):
        """Hold these variables at these values. Returns a function that restores their bounds."""
        before=list(s.lb),list(s.ub); start=np.cumsum([0]+[len(v) for v in s.lb])
        index=np.asarray(index,int); slot=np.searchsorted(start,index,'right')-1
        for k in np.unique(slot):
            at=index[slot==k]-start[k]
            for bounds in (s.lb,s.ub): bounds[k]=bounds[k].copy(); bounds[k][at]=np.asarray(value)[slot==k]
        def undo(): s.lb,s.ub=before
        return undo

    def _hard(s):
        """Integer variables other than storage directions."""
        soft=[d for _,_,d in s.exclusive]
        ints=np.concatenate(s.integer)
        return np.setdiff1d(ints,np.concatenate(soft)) if soft else ints

    def _both(s,x):
        """Directions of the stores and hours that charge and discharge at once."""
        return np.concatenate([k[np.minimum(x[c],x[d])>=1e-4] for c,d,k in s.exclusive])

    def _one_way(s,x):
        return len(s._both(x))==0

    def _solve_directions(s,x,bound,method,tol,threads,time_limit,accept_gap,crossover,mip_gap):
        """Storage that charges and discharges at once in the linear solve: give each such store and hour the direction
        of its net flow and solve again. The first solve bounds the cost from below, so the result is kept only when it is
        proven to be within mip_gap. Returns None when it is not, and the mixed-integer solve decides instead."""
        lb,ub=s.lb,s.ub; lo=np.concatenate(lb); hi=np.concatenate(ub); cost=np.concatenate(s.c)
        charging=np.concatenate([k[x[c]>=x[d]] for c,d,k in s.exclusive]); both=s._both(x); reuse=s.reuse; s.reuse=True
        try:
            for turn in range(10):
                # The overlap can move from hour to hour, so a store that keeps doing it has every hour fixed.
                if turn>1: both=np.concatenate([k for _,_,k in s.exclusive if np.isin(k,both).any()])
                both=both[lo[both]<hi[both]]  # a direction already fixed stays as it is
                one=np.isin(both,charging); lo[both[one]]=1.; hi[both[~one]]=0.
                s.lb,s.ub=[lo],[hi]
                st,x,dual=s.solve(method,tol,threads,time_limit,accept_gap,crossover)
                if st!='Optimal': return None
                gap=max(0.,float(cost@x)-bound)/max(abs(float(cost@x)),1e-9)
                if gap>mip_gap: return None
                both=s._both(x)
                if not len(both): s.report['gap']=gap; return st,x,dual
                charging=np.concatenate([k[x[c]>=x[d]] for c,d,k in s.exclusive])
        finally: s.lb,s.ub,s.reuse=lb,ub,reuse
        return None

    def _solve_mip(s,h,lp,threads,time_limit,accept_gap,mip_gap):
        """Unit commitment: solve the MIP, then fix the integer variables and solve the LP that is left,
        so prices are the duals of the committed dispatch."""
        ints=np.concatenate(s.integer)
        integ=np.zeros(s.n,dtype=np.int32); integ[ints]=1
        lp.integrality_=[highspy.HighsVarType.kInteger if v else highspy.HighsVarType.kContinuous for v in integ]
        if threads: h.setOptionValue('threads',int(threads))
        if time_limit is not None: h.setOptionValue('time_limit',float(time_limit))
        h.setOptionValue('mip_rel_gap',float(mip_gap))
        h.passModel(lp); h.run()
        st=h.modelStatusToString(h.getModelStatus()); rep=solver_report(h)
        x=np.array(h.getSolution().col_value)
        if st!='Optimal' and not within_gap(st,rep,accept_gap):
            s.report=rep; return st,x,np.zeros(s.m)
        fixed=np.round(x[ints])
        lo0=np.array(lp.col_lower_); hi0=np.array(lp.col_upper_); lp.integrality_=[]
        def price(which):
            """Fix these integers and solve what is left, for the prices."""
            lo=lo0.copy(); hi=hi0.copy(); keep=np.isin(ints,which)
            lo[ints[keep]]=fixed[keep]; hi[ints[keep]]=fixed[keep]
            lp.col_lower_=lo; lp.col_upper_=hi
            g=highspy.Highs(); g.setOptionValue('output_flag',False); g.setOptionValue('solver','simplex')
            if threads: g.setOptionValue('threads',int(threads))
            g.passModel(lp); g.run()
            return g.modelStatusToString(g.getModelStatus()), g.getSolution()
        # A fixed storage direction would hide the price at which an idle battery would switch, so it is left free
        # unless that lets a battery charge and discharge at once.
        st2,sol=price(s._hard())
        if s.exclusive and (st2!='Optimal' or not s._one_way(np.array(sol.col_value))): st2,sol=price(ints)
        # The best commitment found in the time allowed is kept; its status and gap stay in the report.
        rep['commitment_status']=st; s.report=rep
        return (st if st2=='Optimal' else st2), np.array(sol.col_value), np.array(sol.row_dual)

def _finite(v):
    v=float(v)
    return v if np.isfinite(v) else None

def gap_limit(accept_gap):
    """None, or a finite gap tolerance. Raises if the value is not usable."""
    if accept_gap is None: return None
    v=float(accept_gap)
    if not np.isfinite(v) or v<0: raise ValueError('accept_gap must be finite and >= 0')
    return v

def reported_figure(gap, objective_error, feasible):
    """The number accept_gap is compared with.

    HiGHS puts the relative MIP gap in mip_gap and leaves it infinite for an LP.
    An LP reports the primal-dual objective error instead. A solution that is not
    primal feasible has no figure, even if the error field is zero.
    """
    g=None if gap is None else _finite(gap)
    e=None if objective_error is None else _finite(objective_error)
    if g is not None: return g
    if feasible and e is not None: return e
    return None

def solver_report(h):
    """Relative gap and primal-dual objective error from a finished HiGHS run."""
    info=h.getInfo()
    gap=_finite(info.mip_gap)
    err=_finite(info.primal_dual_objective_error)
    feasible=int(info.primal_solution_status)==int(highspy.kSolutionStatusFeasible)
    return dict(gap=gap, objective_error=err, feasible=feasible,
                reported=reported_figure(gap, err, feasible))

def within_gap(status, report, accept_gap):
    """True when a time-limited feasible solve is inside accept_gap."""
    limit=gap_limit(accept_gap)
    if limit is None or status!='Time limit reached' or not report.get('feasible'): return False
    rel=report.get('reported')
    return rel is not None and rel<=limit

def check_status(status, report, accept_gap, what):
    """Accept an optimal solve, or a time-limited one inside accept_gap. Otherwise raise.

    A kept time-limited solve is marked flagged. gap is the MIP relative gap when HiGHS
    reported one; objective_error is the primal-dual figure.
    """
    if report is None: report={}
    meta=dict(status=status, flagged=False, gap=report.get('gap'), objective_error=report.get('objective_error'))
    if status=='Optimal': return meta
    if within_gap(status, report, accept_gap):
        meta['flagged']=True
        return meta
    raise RuntimeError(f'{what}: {status}')
