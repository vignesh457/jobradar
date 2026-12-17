from . import standard_ats as s, workday as w, enterprise as e, bigtech as b, generic as g, htmllist as h

# type -> (list_jobs(src, company), detail(src, job) or None)
REGISTRY = {
    "greenhouse": (s.greenhouse_list, s.greenhouse_detail),
    "lever": (s.lever_list, None),
    "ashby": (s.ashby_list, None),
    "smartrecruiters": (s.smartrecruiters_list, s.smartrecruiters_detail),
    "workable": (s.workable_list, s.workable_detail),
    "darwinbox": (s.darwinbox_list, None),
    "zwayam": (s.zwayam_list, None),
    "turbohire": (s.turbohire_list, None),
    "spire2grow": (s.spire2grow_list, None),
    "jibe": (e.jibe_list, None),
    "ibm": (b.ibm_list, None),
    "sf_jobs": (e.sf_jobs_list, None),
    "pinpoint": (s.pinpoint_list, None),
    "hibob": (s.hibob_list, None),
    "recruitee": (s.recruitee_list, None),
    "workday": (w.workday_list, w.workday_detail),
    "eightfold": (e.eightfold_list, e.eightfold_detail),
    "oracle_hcm": (e.oracle_hcm_list, e.oracle_hcm_detail),
    "sf_rmk": (e.sf_rmk_list, e.sf_rmk_detail),
    "phenom": (e.phenom_list, None),
    "talentbrew": (e.talentbrew_list, e.talentbrew_detail),
    "amazon": (b.amazon_list, None),
    "google": (b.google_list, None),
    "apple": (b.apple_list, b.apple_detail),
    "uber": (b.uber_list, None),
    "infosys": (b.infosys_list, None),
    "atlassian": (b.atlassian_list, None),
    "linkedin_company": (b.linkedin_company_list, None),
    "avature": (h.avature, h.html_detail),
    "html_list": (h.html_list, h.html_detail),
    "api": (g.api_list, None),      # learned from a careers page's own network requests
    "dom": (g.dom_list, None),      # read from the rendered careers page (needs the browser)
}

# sources that can only run in the browser
BROWSER_ONLY = {"dom"}
