-- Synthetic example for a disposable, migrated PostgreSQL database only.
INSERT INTO buyer_seats(buyer_id,bidder_id,display_name,currency_code)
VALUES ('101','901','Coastal Demo','USD'),('102','902','Other seat','EUR');
INSERT INTO users(id,email,role) VALUES ('analyst','review@example.test','read');
INSERT INTO user_buyer_seat_permissions(id,user_id,buyer_id) VALUES ('grant1','analyst','101');
INSERT INTO pretargeting_configs(bidder_id,config_id,billing_id,display_name) VALUES ('901','201','301','Mobile');
INSERT INTO creatives(id,buyer_id,format,canonical_size,approval_status) VALUES
 ('hero','101','HTML','Non-Standard (360x740)','APPROVED'),
 ('banner','101','HTML','320x50','APPROVED');
INSERT INTO campaigns(id,name) VALUES ('spring','Spring acquisitions');
INSERT INTO creative_campaigns(creative_id,campaign_id) VALUES ('hero','spring'),('banner','spring');
INSERT INTO campaign_delivery_goals(buyer_id,campaign_id,event_type,target_cpa,min_daily_conversions,updated_by)
VALUES ('101','spring','purchase',9,9,'analyst');

CREATE TEMP TABLE history AS
 SELECT current_date-i metric_date,i,CASE WHEN i>30 THEN 3000 ELSE 1000 END small_imps
 FROM generate_series(1,60) i;
INSERT INTO home_geo_daily(metric_date,buyer_account_id,country,bid_requests,bids,reached_queries,impressions)
 SELECT metric_date,'101','Coast',8000000,80000,20000,small_imps FROM history
 UNION ALL SELECT metric_date,'101','Valley',2000000,120000,30000,19000 FROM history;
INSERT INTO home_publisher_daily(metric_date,buyer_account_id,publisher_id,publisher_name,bid_requests,bids,reached_queries,impressions)
 SELECT metric_date,'101','p1','Beach Media',8000000,80000,20000,small_imps FROM history
 UNION ALL SELECT metric_date,'101','p2','River Media',2000000,120000,30000,19000 FROM history;
INSERT INTO home_seat_daily(metric_date,buyer_account_id,bid_requests,bids,reached_queries,impressions)
 SELECT metric_date,'101',10000000,200000,50000,small_imps+19000 FROM history;
INSERT INTO home_config_daily(metric_date,buyer_account_id,billing_id,reached_queries,impressions)
 SELECT metric_date,'101','301',50000,small_imps+19000 FROM history;
INSERT INTO rtb_buyer_spend_daily(metric_date,buyer_account_id,impressions,spend_micros)
 SELECT metric_date,'101',small_imps+19000,100000000 FROM history;
INSERT INTO config_creative_daily(metric_date,buyer_account_id,billing_id,creative_id,creative_size,reached_queries,impressions,spend_micros)
 SELECT metric_date,'101','301','hero','360x740',20000,small_imps,60000000 FROM history
 UNION ALL SELECT metric_date,'101','301','banner','320x50',30000,19000,40000000 FROM history;
INSERT INTO config_size_daily(metric_date,buyer_account_id,billing_id,creative_size,reached_queries,impressions,spend_micros)
 SELECT metric_date,buyer_account_id,billing_id,creative_size,reached_queries,impressions,spend_micros FROM config_creative_daily WHERE buyer_account_id='101';
INSERT INTO config_geo_daily(metric_date,buyer_account_id,billing_id,country,reached_queries,impressions,spend_micros)
 SELECT metric_date,'101','301',country,reached_queries,impressions,CASE country WHEN 'Coast' THEN 60000000 ELSE 40000000 END FROM home_geo_daily WHERE buyer_account_id='101';
INSERT INTO config_publisher_daily(metric_date,buyer_account_id,billing_id,publisher_id,publisher_name,reached_queries,impressions,spend_micros)
 SELECT metric_date,'101','301',publisher_id,publisher_name,reached_queries,impressions,CASE publisher_id WHEN 'p1' THEN 60000000 ELSE 40000000 END FROM home_publisher_daily WHERE buyer_account_id='101';
INSERT INTO conversion_events(event_id,source_type,buyer_id,billing_id,creative_id,event_type,event_value,currency,country,publisher_id,attribution_type,event_ts,fraud_status)
 SELECT concat(i,'-',j),'appsflyer','101','301',CASE WHEN j<=8 THEN 'hero' ELSE 'banner' END,'purchase',18,'USD',
 CASE WHEN j<=8 THEN 'Coast' ELSE 'Valley' END,CASE WHEN j<=8 THEN 'p1' ELSE 'p2' END,'last_click',metric_date+interval '12 hours','clean'
 FROM history CROSS JOIN generate_series(1,10) j;
INSERT INTO conversion_attribution_joins(conversion_event_id,conversion_event_ts,buyer_id,source_type,join_mode,join_status,confidence)
 SELECT id,event_ts,buyer_id,source_type,'exact_clickid','matched',1 FROM conversion_events WHERE buyer_id='101';
INSERT INTO conversion_aggregates_daily(agg_date,buyer_id,billing_id,creative_id,country,publisher_id,source_type,event_type,event_count)
 SELECT event_ts::date,buyer_id,billing_id,creative_id,country,publisher_id,source_type,event_type,count(*)
 FROM conversion_events WHERE buyer_id='101' GROUP BY 1,2,3,4,5,6,7,8;
INSERT INTO optimization_models(model_id,buyer_id,name,model_type) VALUES ('example','101','Sample','rules');
INSERT INTO pretargeting_pending_changes(id,billing_id,config_id,change_type,field_name,value,reason,status,applied_at)
 VALUES (501,'301','201','set_maximum_qps','maximum_qps','120','optimizer_proposal:q1','applied',current_date-30),
        (502,'301','201','set_maximum_qps','maximum_qps','115','optimizer_proposal:q2','pending',NULL);
INSERT INTO qps_allocation_proposals(proposal_id,model_id,buyer_id,billing_id,status,applied_at,current_qps,proposed_qps,projected_impact,updated_at)
 VALUES ('q1','example','101','301','applied',current_date-31,130,120,'{"apply":{"pending_change_id":501}}',current_date-31),
        ('q2','example','101','301','applied',current_date-2,120,115,'{"apply":{"pending_change_id":502}}',current_date-2);
