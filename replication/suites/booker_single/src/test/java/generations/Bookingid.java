package generations;

import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import static config.RestfulBookerAPI.*;
import static io.restassured.RestAssured.given;

public class Bookingid {

    public Response getBooking(int bookingId) {
        return given()
                .header("Content-Type", "application/json")
                .when()
                .get(BASE_URL + "/booking/" + bookingId);
    }

    public Response updateBooking(int bookingId, String authToken, String bookingData) {
        return given()
                .header("Content-Type", "application/json")
                .header("Authorization", authToken)
                .body(bookingData)
                .when()
                .put(BASE_URL + "/booking/" + bookingId);
    }

    public Response partialUpdateBooking(int bookingId, String authToken, String bookingData) {
        return given()
                .header("Content-Type", "application/json")
                .header("Authorization", authToken)
                .body(bookingData)
                .when()
                .patch(BASE_URL + "/booking/" + bookingId);
    }

    public Response deleteBooking(int bookingId, String authToken) {
        return given()
                .header("Authorization", authToken)
                .when()
                .delete(BASE_URL + "/booking/" + bookingId);
    }

    @Test
    public void getBookingHappyPath() {
        int bookingId = 7;
        Response response = getBooking(bookingId);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        System.out.println("Booking Information: " + response.getBody().asString());
    }

    @Test
    public void getBookingNotFound() {
        int bookingId = 9999; // Assuming this ID does not exist
        Response response = getBooking(bookingId);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertEquals(response.getBody().asString(), "Not Found");
    }

    @Test
    public void updateBookingHappyPath() {
        int bookingId = 7;
        String authToken = "validAuthToken"; // Replace with a valid token
        String bookingData = "{\"firstname\":\"FixtureGivenOne\", \"lastname\":\"FixtureFamilyOne\", \"totalprice\":111, \"depositpaid\":true, \"bookingdates\":{\"checkin\":\"2023-01-01\", \"checkout\":\"2023-01-02\"}, \"additionalneeds\":\"Breakfast\"}";
        
        Response response = updateBooking(bookingId, authToken, bookingData);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        System.out.println("Updated Booking: " + response.getBody().asString());
    }

    @Test
    public void updateBookingInvalidData() {
        int bookingId = 7;
        String authToken = "validAuthToken"; // Replace with a valid token
        String bookingData = "{\"firstname\":\"\", \"lastname\":\"\", \"totalprice\":\"invalid\", \"depositpaid\":\"notBoolean\"}"; // Invalid data
        
        Response response = updateBooking(bookingId, authToken, bookingData);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.getBody().asString(), "invalid request");
    }

    @Test
    public void partialUpdateBookingHappyPath() {
        int bookingId = 7;
        String authToken = "validAuthToken"; // Replace with a valid token
        String bookingData = "{\"firstname\":\"FixtureGivenTwo\"}"; // Only updating firstname
        
        Response response = partialUpdateBooking(bookingId, authToken, bookingData);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        System.out.println("Partially Updated Booking: " + response.getBody().asString());
    }

    @Test
    public void deleteBookingHappyPath() {
        int bookingId = 7;
        String authToken = "validAuthToken"; // Replace with a valid token
        
        Response response = deleteBooking(bookingId, authToken);
        Assert.assertEquals(response.getStatusCode(), 201);
        Assert.assertEquals(response.getBody().asString(), "Booking deleted");
    }

    @Test
    public void deleteBookingNotFound() {
        int bookingId = 9999; // Assuming this ID does not exist
        String authToken = "validAuthToken"; // Replace with a valid token
        
        Response response = deleteBooking(bookingId, authToken);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertEquals(response.getBody().asString(), "Not Found");
    }
}